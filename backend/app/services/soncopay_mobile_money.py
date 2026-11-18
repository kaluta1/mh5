"""SoncoPay mobile money on MyHigh5's own payment page (phone approval).

Until 2026-11 a mobile money payment was only opened at SoncoPay (methods [code]) and the member was sent to
SoncoPay's hosted page, which asked the phone number. MyHigh5 showed no local amount, no fee, no phone check and
no "approve on your phone" step, and a payment nobody started stayed `new` with a generic "waiting" message.

This module adds the documented direct flow (SoncoPay API v1 / official SDK: GET /v1/payments/{id}/methods,
POST /v1/payments/{id}/method):

  1. the deposit and its SoncoPay payment are created exactly as before (status `new`, no method started);
  2. quote(): SoncoPay's OWN figure for this payment and operator (estimated_payer_total in the operator's
     currency, operator fee included). Nothing is converted or recalculated here;
  3. request_on_phone(): the member confirmed that figure and typed a number. The number is checked and
     normalised for the operator's country, the payment is read again, and only when it waits for a method
     (`new` / next_action choose_method, or after a declined request) is ONE approval request sent
     (method mobile_money, code, phone). A request already waiting on the phone is never sent twice;
  4. the payment is then read and confirmed by the existing path only (soncopay_payments.apply_locked:
     identity, amount, currency, mode, paid_as mobile money). Nothing here credits anything.

MyHigh5 never asks for, receives or stores a mobile money PIN. A full phone number is never logged, stored or
returned: only a masked form (+256 ••••• 123).
"""
from __future__ import annotations

import asyncio
import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Mapping, Optional

from sqlalchemy.orm import Session

from app.models.payment import Deposit, DepositStatus
from app.services import soncopay_payments as scp
from app.services.soncopay_client import SoncoPayError

logger = logging.getLogger(__name__)

# International dialling codes of the countries where SoncoPay lists mobile money (same table as Kinjy and DSM).
DIAL_CODES = {"BJ": "229", "TG": "228", "CI": "225", "SN": "221", "BF": "226", "ML": "223", "NE": "227",
              "GN": "224", "CM": "237", "CG": "242", "GA": "241", "CD": "243", "TD": "235", "CF": "236",
              "GH": "233", "NG": "234", "KE": "254", "RW": "250", "UG": "256", "TZ": "255", "ZM": "260",
              "MZ": "258", "SL": "232", "LR": "231", "GM": "220", "MW": "265", "ET": "251", "MG": "261"}
# Countries where a leading 0 is only a NATIONAL trunk prefix (0700... -> +256 700...). Elsewhere (Côte d'Ivoire,
# Benin, Congo, Gabon...) the 0 belongs to the international number (+225 07...) and is kept.
TRUNK_ZERO = {"UG", "KE", "RW", "ZM", "TZ", "GH", "NG", "CD", "SL", "MW", "ET", "MG", "LR"}
# The shape shown under the phone field (never a real number).
PHONE_EXAMPLES = {"UG": "+256 7XX XXX XXX", "CI": "+225 07 XX XX XX XX", "SN": "+221 7X XXX XX XX",
                  "BJ": "+229 01 XX XX XX XX", "CM": "+237 6XX XX XX XX", "KE": "+254 7XX XXX XXX",
                  "RW": "+250 7XX XXX XXX", "ZM": "+260 9XX XXX XXX", "SL": "+232 XX XXX XXX",
                  "TG": "+228 9X XX XX XX", "CD": "+243 8XX XXX XXX", "CG": "+242 06 XXX XXXX",
                  "GA": "+241 0X XX XX XX", "MZ": "+258 8X XXX XXXX", "GH": "+233 2X XXX XXXX",
                  "TZ": "+255 7XX XXX XXX", "BF": "+226 7X XX XX XX", "ML": "+223 7X XX XX XX",
                  "NE": "+227 9X XX XX XX", "GN": "+224 6XX XX XX XX", "NG": "+234 80X XXX XXXX",
                  "MW": "+265 99X XX XX XX"}

# Payment states a member reads (customer wording lives in the frontend, never the provider's raw text).
STAGES = ("created", "awaiting_phone", "initiating", "awaiting_authorization", "awaiting_customer", "declined",
          "processing", "pending_verification", "successful", "failed", "expired", "cancelled", "refunded")
# Provider statuses after which nothing more can be asked on the phone.
CLOSED_STATUSES = {"paid", "expired", "failed", "refunded", "partially_refunded", "partially_paid", "cancelled",
                   "canceled", "confirming", "underpaid"}

# One approval request at a time per deposit in this process (the backend runs one uvicorn worker; the provider
# re-read below is the guard across processes).
_locks: Dict[int, asyncio.Lock] = {}


class MobileMoneyError(Exception):
    """A refusal the member can act on. `code` is stable; `message` is safe to show (no provider text)."""

    def __init__(self, code: str, message: str, *, status_code: int = 400, extra: Optional[dict] = None):
        super().__init__(message)
        self.code, self.message, self.status_code, self.extra = code, message, status_code, extra or {}

    def detail(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


# ---------------------------------------------------------------------------
# Phone numbers
# ---------------------------------------------------------------------------

def mask_phone(phone: Optional[str]) -> Optional[str]:
    """+256700000123 -> "+256 ••••• 123". Never a full number in an answer, a report or a log."""
    digits = "".join(c for c in str(phone or "") if c.isdigit())
    if len(digits) < 6:
        return None
    code = next((c for c in sorted(set(DIAL_CODES.values()), key=len, reverse=True) if digits.startswith(c)), "")
    return f"+{code} ••••• {digits[-3:]}" if code else f"••••• {digits[-3:]}"


def normalize_phone(phone: Optional[str], countries: Iterable[str]) -> str:
    """The number in international form (+256700000123), or MobileMoneyError BEFORE anything reaches SoncoPay.

    Accepts "+256 700 000 123", "00256...", "256700000123" and the local form "0700 000 123" (the country code of
    the operator's country is added, a national 0 dropped). An operator of one country only takes numbers of that
    country. The operator is NOT guessed from the prefix (number portability): the operator refuses a number that
    is not its own, and the member is told so.
    """
    raw = str(phone or "").strip()
    if len(raw) > 32:
        raise MobileMoneyError("PHONE_INVALID", "This mobile money number is not valid.")
    digits = "".join(c for c in raw if c.isdigit())
    if not digits:
        raise MobileMoneyError("PHONE_REQUIRED", "Enter the mobile money number that will approve the payment.")
    if any(c not in "+0123456789 -.()" for c in raw):
        raise MobileMoneyError("PHONE_INVALID", "This mobile money number is not valid.")
    where = [c for c in (str(x).upper() for x in countries or []) if c in DIAL_CODES]
    codes = [DIAL_CODES[c] for c in where]
    if raw.startswith("+"):
        pass
    elif digits.startswith("00"):
        digits = digits[2:]
    elif len(codes) == 1 and digits.startswith(codes[0]) and len(digits) > len(codes[0]) + 6:
        pass
    elif len(codes) == 1:
        digits = codes[0] + (digits.lstrip("0") if where[0] in TRUNK_ZERO else digits)
    else:
        raise MobileMoneyError("PHONE_INVALID", "Enter the number with its country code, for example +256 7XX XXX XXX.")
    if not 8 <= len(digits) <= 15:
        raise MobileMoneyError("PHONE_INVALID", "This mobile money number is not valid.")
    if codes:
        code = next((c for c in codes if digits.startswith(c)), None)
        if code is None:
            allowed = ", ".join(f"+{DIAL_CODES[c]}" for c in where)
            raise MobileMoneyError("PHONE_COUNTRY", f"This operator only accepts numbers starting with {allowed}.")
        rest = digits[len(code):]
        country = next(c for c in where if DIAL_CODES[c] == code)
        if rest.startswith("0") and country in TRUNK_ZERO:          # +256 0700...: national 0 typed as well
            rest = rest.lstrip("0")
        if not 6 <= len(rest) <= 12:
            raise MobileMoneyError("PHONE_INVALID", "This mobile money number is not valid.")
        digits = code + rest
    return "+" + digits


def phone_hint(countries: Iterable[str]) -> Dict[str, Optional[str]]:
    """Dial code and example for an operator of exactly one country (None otherwise)."""
    where = [str(c).upper() for c in countries or []]
    one = where[0] if len(where) == 1 else None
    return {"dial_code": f"+{DIAL_CODES[one]}" if one in DIAL_CODES else None,
            "phone_example": PHONE_EXAMPLES.get(one) or (f"+{DIAL_CODES[one]} …" if one in DIAL_CODES else None)}


# ---------------------------------------------------------------------------
# What the member reads, from SoncoPay's own answer
# ---------------------------------------------------------------------------

def _short_error(value: Any) -> Optional[str]:
    """SoncoPay's last_error reduced to a stable code-like word; never shown verbatim, never personal data."""
    if not value:
        return None
    if isinstance(value, dict):
        value = value.get("code") or value.get("reason") or value.get("message") or ""
    word = "".join(ch for ch in str(value).lower()[:60] if ch.isalnum() or ch in "_ -").strip()
    return word[:60] or "declined"


def stage_of(payment: Mapping[str, Any]) -> str:
    """The member's step, from SoncoPay's status AND next_action (documented: `new` means no method is active; a
    declined request puts the payment back to `new` with last_error and next_action choose_method)."""
    status = str(payment.get("status") or "").lower()
    action = payment.get("next_action") if isinstance(payment.get("next_action"), dict) else {}
    kind = str(action.get("type") or "")
    if status == "paid":
        return "successful"
    if status in ("refunded", "partially_refunded"):
        return "refunded"
    if status in ("expired", "failed"):
        return status
    if status in ("cancelled", "canceled"):
        return "cancelled"
    if status == "confirming" or kind == "wait_for_confirmation":
        return "processing"
    if kind == "approve_on_phone":
        return "awaiting_authorization"
    if kind == "redirect":
        return "awaiting_customer"
    if kind == "choose_method" or status == "new":
        return "declined" if (payment.get("last_error") or action.get("last_error")) else "awaiting_phone"
    if status in ("underpaid", "partially_paid"):
        return "pending_verification"
    return "pending_verification"                       # unknown: looked at, never credited


def view(payment: Mapping[str, Any]) -> Dict[str, Any]:
    """The safe part of a SoncoPay mobile money payment for the member's page: stage, the amount the phone will
    show (SoncoPay's own figure), a masked number, an https operator page when SoncoPay gives one."""
    action = payment.get("next_action") if isinstance(payment.get("next_action"), dict) else {}
    kind = str(action.get("type") or "") or None
    url = str(action.get("url") or "") if kind == "redirect" else ""
    out: Dict[str, Any] = {
        "stage": stage_of(payment),
        "action": kind,
        "phone_masked": mask_phone(action.get("phone")),
        "pay_amount": _decimal_text(action.get("amount")),
        "pay_currency": (str(action.get("currency") or "").upper()[:10] or None) if action.get("amount") else None,
        "operator": (str(action.get("operator"))[:40] if action.get("operator") else None),
        "operator_url": url if url.startswith("https://") else None,
        "last_error": _short_error(payment.get("last_error") or action.get("last_error")),
        "expires_at": action.get("expires_at") or payment.get("expires_at"),
    }
    return out


def _decimal_text(value: Any) -> Optional[str]:
    if value in (None, ""):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return format(number, "f") if number.is_finite() and number > 0 else None


# ---------------------------------------------------------------------------
# Quote and request
# ---------------------------------------------------------------------------

def _mobile_deposit(db: Session, deposit_id: int, user_id: int) -> Deposit:
    deposit = db.query(Deposit).filter(Deposit.id == deposit_id).first()
    if deposit is None or deposit.user_id != user_id:
        # The member's own payment only: nobody (not even an administrator) sends a request to someone's phone.
        raise MobileMoneyError("NOT_FOUND", "Payment not found.", status_code=404)
    if not scp.is_soncopay(deposit) or not scp.is_mobile_money(scp.deposit_method(deposit)):
        raise MobileMoneyError("NOT_MOBILE_MONEY", "This payment is not a mobile money payment.", status_code=409)
    if not deposit.external_payment_id:
        raise MobileMoneyError("PAYMENT_NOT_OPEN", "This payment is not open at the provider. Start a new payment.",
                               status_code=409)
    return deposit


def _method_entry(deposit: Deposit) -> Dict[str, Any]:
    """The account method of this deposit (countries, currency), from SoncoPay's cached list when present."""
    code = scp.deposit_method(deposit)
    for entry in scp._methods_cache.get("methods") or []:
        if entry.get("code") == code:
            return entry
    return {"code": code, "countries": [], "currency": None}


async def _load_methods(db: Session) -> None:
    """Fill SoncoPay's method list (cached 10 minutes) so the operator's country is known after a restart.
    When SoncoPay cannot be read the number must simply be typed with its country code."""
    try:
        await scp.account_methods(db)
    except Exception:  # noqa: BLE001 - only a hint for the phone check
        db.rollback()


def quote_from_methods(answer: Mapping[str, Any], code: str) -> Optional[Dict[str, Any]]:
    """SoncoPay's figure for THIS payment and operator (GET /v1/payments/{id}/methods), or None."""
    for option in answer.get("methods") or []:
        if not isinstance(option, dict) or option.get("method") != "mobile_money":
            continue
        if code not in (option.get("code"), (option.get("choose") or {}).get("code")):
            continue
        total = _decimal_text(option.get("estimated_payer_total") or option.get("estimated_pay_amount"))
        if total is None:
            return None
        return {"currency": str(option.get("pay_currency") or option.get("currency") or "").upper()[:10] or None,
                "payer_total": total,
                "pay_amount": _decimal_text(option.get("estimated_pay_amount")),
                "operator_fee": _decimal_text(option.get("estimated_operator_fee")),
                "operator_fee_percent": _decimal_text(option.get("operator_fee_percent")),
                "service_fee": _decimal_text(option.get("service_fee")),
                "expires_at": answer.get("expires_at")}
    return None


def _base(deposit: Deposit) -> Dict[str, Any]:
    entry = _method_entry(deposit)
    return {"deposit_id": deposit.id, "order_id": deposit.order_id, "payment_method": scp.deposit_method(deposit),
            "payment_method_label": scp.method_label(scp.deposit_method(deposit)),
            "price_amount": f"{scp.money(deposit.amount):.2f}", "price_currency": (deposit.currency or "USD").upper(),
            "countries": entry.get("countries") or [], **phone_hint(entry.get("countries") or [])}


async def quote(db: Session, deposit_id: int, user_id: int) -> Dict[str, Any]:
    """What the phone will be asked for this payment, as SoncoPay computes it. No side effect at SoncoPay."""
    await _load_methods(db)
    deposit = _mobile_deposit(db, deposit_id, user_id)
    base = _base(deposit)
    code = scp.deposit_method(deposit)[len(scp.MOBILE_MONEY_PREFIX):]
    client = scp.client_for(db, deposit.provider_environment)
    payment_id = str(deposit.external_payment_id)
    db.rollback()
    try:
        answer = await client.payment_methods(payment_id)
    except SoncoPayError as exc:
        logger.warning("SoncoPay mobile money quote unavailable for deposit %s (%s)", deposit_id,
                       exc.code or exc.status_code)
        return {**base, "quote": None}
    return {**base, "quote": quote_from_methods(answer, code)}


def _same_amount(a: Any, b: Any) -> bool:
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError):
        return False


async def request_on_phone(db: Session, deposit_id: int, user_id: int, *, phone: str,
                           confirmed_total: Optional[str], confirmed_currency: Optional[str]) -> Dict[str, Any]:
    """Send ONE approval request to the member's phone for this payment, after they confirmed SoncoPay's figure.

    Refused before SoncoPay is called: not the member's payment, not mobile money, not open, invalid number.
    Read from SoncoPay first: a request already waiting on the phone is returned as it is (no second request); a
    closed payment is returned as it is; a changed figure is refused with the new one (QUOTE_CHANGED) so the
    member confirms it again.
    """
    await _load_methods(db)
    deposit = _mobile_deposit(db, deposit_id, user_id)
    if deposit.status != DepositStatus.PENDING:
        raise MobileMoneyError("PAYMENT_CLOSED", "This payment can no longer be paid. Start a new payment.",
                               status_code=409)
    entry = _method_entry(deposit)
    number = normalize_phone(phone, entry.get("countries") or [])
    code = scp.deposit_method(deposit)[len(scp.MOBILE_MONEY_PREFIX):]
    lock = _locks.setdefault(int(deposit_id), asyncio.Lock())
    if lock.locked():
        raise MobileMoneyError("REQUEST_IN_PROGRESS", "A payment request is already being sent. Please wait.",
                               status_code=409)
    try:
        async with lock:
            return await _request_locked(db, deposit, deposit_id, code, number, confirmed_total, confirmed_currency)
    finally:
        if not lock.locked():
            _locks.pop(int(deposit_id), None)


async def _request_locked(db: Session, deposit: Deposit, deposit_id: int, code: str, number: str,
                          confirmed_total: Optional[str], confirmed_currency: Optional[str]) -> Dict[str, Any]:
    base = _base(deposit)
    client = scp.client_for(db, deposit.provider_environment)
    payment_id = str(deposit.external_payment_id)
    db.rollback()
    try:
        current = await client.retrieve_payment(payment_id)
    except SoncoPayError as exc:
        logger.warning("SoncoPay payment of deposit %s unreadable before a phone request (%s)", deposit_id,
                       exc.code or exc.status_code)
        raise MobileMoneyError("PROVIDER_UNAVAILABLE", "The payment provider could not be reached. "
                               "Nothing was sent to your phone. Please try again in a few minutes.",
                               status_code=503) from None
    stage = stage_of(current)
    if stage not in ("awaiting_phone", "declined") or str(current.get("status") or "").lower() in CLOSED_STATUSES:
        # Already waiting on the phone, at an operator page, being confirmed or closed: never a second request.
        payload = scp.status_payload(_apply(db, deposit_id, current))
        return {**base, **payload, "mobile_money": view(current), "sent": False}
    try:
        methods = await client.payment_methods(payment_id)
    except SoncoPayError:
        methods = {}
    fresh = quote_from_methods(methods, code)
    if fresh is None:
        raise MobileMoneyError("QUOTE_UNAVAILABLE", "The amount in your currency could not be confirmed. "
                               "Nothing was sent to your phone. Please try again in a few minutes.",
                               status_code=503)
    if not (_same_amount(fresh["payer_total"], confirmed_total)
            and str(confirmed_currency or "").upper() == str(fresh["currency"] or "").upper()):
        raise MobileMoneyError("QUOTE_CHANGED", "The amount to pay has changed. Please check it and confirm again.",
                               status_code=409, extra={"quote": fresh})
    choice = {"method": "mobile_money", "code": code, "phone": number, "return_url": scp.return_url(deposit_id)}
    operator = next((m.get("operator") for m in (methods.get("methods") or [])
                     if isinstance(m, dict) and code in (m.get("code"), (m.get("choose") or {}).get("code"))
                     and m.get("operator_required") and m.get("operator")), None)
    if operator:
        choice["operator"] = str(operator)
    try:
        answer = await client.choose_method(payment_id, choice)
    except SoncoPayError as exc:
        logger.warning("SoncoPay refused the phone request of deposit %s (HTTP %s code=%s)", deposit_id,
                       exc.status_code, exc.code)
        if exc.status_code is None:
            # No answer: the request may or may not have reached SoncoPay. The member checks the status
            # (which reads SoncoPay) before anything is sent again.
            raise MobileMoneyError("REQUEST_UNCONFIRMED", "We could not confirm that the request reached your "
                                   "phone. Check your phone, then check the payment status before trying again.",
                                   status_code=503) from None
        if exc.code in ("phone_invalid", "payer_invalid", "destination_invalid"):
            raise MobileMoneyError("PHONE_REJECTED", "The operator did not accept this number. Check that it "
                                   "is a number of this operator and try again.") from None
        raise MobileMoneyError("PROVIDER_REFUSED", "The payment request could not be sent. Nothing was "
                               "charged. Please try again or choose another method.", status_code=502) from None
    if not str(answer.get("id") or "").startswith("pay_"):
        # Some versions answer with the payment, others with an action only: read the payment itself.
        try:
            answer = await client.retrieve_payment(payment_id)
        except SoncoPayError:
            answer = {**current, "next_action": {"type": "approve_on_phone"}}
    logger.info("SoncoPay phone request sent for deposit %s to %s", deposit_id, mask_phone(number))
    payload = scp.status_payload(_apply(db, deposit_id, answer))
    return {**base, **payload, "mobile_money": view(answer), "sent": True}


def _apply(db: Session, deposit_id: int, payment: Mapping[str, Any]) -> Deposit:
    """The existing authoritative path (identity, amount, mode, paid_as). Commits only a matching answer."""
    outcome, deposit = scp.apply_locked(db, deposit_id, payment)
    if outcome == "SYNCED":
        db.commit()
    return db.query(Deposit).filter(Deposit.id == deposit_id).one()
