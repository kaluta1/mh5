"""SoncoPay mobile money on MyHigh5's own page (phone approval), app/services/soncopay_mobile_money.py.

Reported on another site (2026-11): an Airtel Money Uganda payment stayed `new`, no request reached the phone and
the page loaded forever. On MyHigh5 a mobile money payment was only opened at SoncoPay and the member was sent to
SoncoPay's hosted page with no local amount, no number check and no "approve on your phone" step.

  1. the phone number: normalised for the operator's country, refused before SoncoPay is called, always masked;
  2. the quote: SoncoPay's own figure for THIS payment (operator fee included), nothing recalculated;
  3. the request: sent once after the member confirmed that figure; never twice while one waits on the phone; a
     changed figure must be confirmed again; a declined request can be sent again; no answer = not resent blindly;
  4. the member's step read from SoncoPay (awaiting authorization, declined, paid...), and payment only through
     the existing confirmation path (one commission whatever arrives twice);
  5. only the member's own payment; crypto and card payments are untouched.

SoncoPay is a fake (httpx.MockTransport); every key, number and account is SYNTHETIC.
"""
from __future__ import annotations

import json

import httpx
import pytest

from app.models.affiliate import AffiliateCommission
from app.models.payment import Deposit, DepositStatus
from app.services import soncopay_client
from app.services import soncopay_mobile_money as smm
from app.services import soncopay_payments as scp
from tests.unit.test_admin_security_hardening import bearer
from tests.unit.test_dual_cashout import ledger, member, no_network  # noqa: F401
from tests.unit.test_new_business_model import world  # noqa: F401
from tests.unit.test_soncopay_payments import (  # noqa: F401
    CREATE,
    FakeSonco,
    buyer,
    configure,
    deposit_of,
    environment,
)

pytestmark = pytest.mark.unit

AIRTEL_UG = {"method": "mobile_money", "code": "airtel_ug", "kind": "mobile_money", "label": "Airtel Money",
             "operator": None, "countries": ["UG"], "currency": "UGX", "redirect": False, "fields": ["phone"]}
MTN_CI = {"method": "mobile_money", "code": "mtn_ci", "kind": "mobile_money", "label": "MTN Mobile Money",
          "operator": "MTN", "countries": ["CI"], "currency": "XOF", "redirect": False, "fields": ["phone"]}
QUOTE, URL = "/api/v1/payments/soncopay/{}/mobile-money/quote", "/api/v1/payments/soncopay/{}/mobile-money/request"


class FakeMobileSonco(FakeSonco):
    """Adds the documented per-payment methods (GET /v1/payments/{id}/methods) and the method choice
    (POST /v1/payments/{id}/method -> next_action approve_on_phone)."""

    def __init__(self):
        super().__init__()
        self.total = "37500"           # estimated_payer_total in UGX, operator fee included
        self.chosen: list = []
        self.choose_status = None      # HTTP status to refuse the choice with
        self.choose_code = None
        self.drop_choose = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        parts = path.split("/")
        if len(parts) == 5 and parts[1:3] == ["v1", "payments"] and parts[4] in ("methods", "method"):
            self.calls.append((request.method, path, "test"))
            p = self.payments.get(parts[3])
            if p is None:
                return httpx.Response(404, json={"detail": "not found"})
            if request.method == "GET" and parts[4] == "methods":
                return httpx.Response(200, json={"status": p["status"], "expires_at": p["expires_at"], "methods": [
                    {"method": "mobile_money", "code": "airtel_ug", "pay_currency": "UGX", "service_fee": "0.10",
                     "estimated_pay_amount": "36950", "operator_fee_percent": "1.5", "estimated_operator_fee": "550",
                     "estimated_payer_total": self.total, "choose": {"method": "mobile_money", "code": "airtel_ug"}},
                    {"method": "mobile_money", "code": "mtn_ci", "pay_currency": "XOF",
                     "estimated_payer_total": "6100", "operator": "MTN", "operator_required": True,
                     "choose": {"method": "mobile_money", "code": "mtn_ci"}}]})
            if request.method == "POST" and parts[4] == "method":
                if self.drop_choose:
                    raise httpx.ConnectError("synthetic: no answer")
                if self.choose_status:
                    return httpx.Response(self.choose_status, json={"detail": "synthetic", "code": self.choose_code})
                body = json.loads(request.content)
                self.chosen.append(body)
                p.update(status="waiting", last_error=None,
                         next_action={"type": "approve_on_phone", "phone": body["phone"], "amount": self.total,
                                      "currency": "UGX", "operator": "Airtel"})
                return httpx.Response(200, json=self.public(p))
        return super().handler(request)


@pytest.fixture(autouse=True)
def mobile_money_on(monkeypatch):
    """This file is the flow with SONCOPAY_MOBILE_MONEY_ENABLED=true. OFF and unset: test_soncopay_mobile_money_switch.py."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "SONCOPAY_MOBILE_MONEY_ENABLED", True)


@pytest.fixture
def fake(monkeypatch):
    f = FakeMobileSonco()
    monkeypatch.setattr(soncopay_client, "_transport", lambda: httpx.MockTransport(f.handler))
    monkeypatch.setattr(soncopay_client, "_backoff", lambda *_a: 0)
    smm._locks.clear()
    from app.core import rate_limit

    rate_limit._buckets.clear()
    return f


def mobile_purchase(client, db, fake, user, method="mm:airtel_ug", key="k-mm"):
    fake.mobile_money = [AIRTEL_UG, MTN_CI]
    created = client.post(CREATE, headers={**bearer(user), "Idempotency-Key": key},
                          json={"amount": 50.0, "currency": "usd", "product_code": "annual_membership",
                                "payment_method": method})
    assert created.status_code == 200, created.text
    return deposit_of(db, created)


def ask(client, user, dep, phone="0700 000 123", total="37500", currency="UGX"):
    return client.post(URL.format(dep.id), headers=bearer(user),
                       json={"phone": phone, "confirmed_total": total, "confirmed_currency": currency})


# ===========================================================================
# 1. Phone numbers
# ===========================================================================

@pytest.mark.parametrize("typed", ["+256 700 000 123", "00256700000123", "256700000123", "0700 000 123",
                                   "700000123", "+256 0700 000 123", "(+256) 700-000-123"])
def test_ugandan_numbers_are_normalised_in_every_usual_form(typed):
    assert smm.normalize_phone(typed, ["UG"]) == "+256700000123"


def test_the_ivorian_leading_zero_is_part_of_the_number():
    assert smm.normalize_phone("07 00 00 00 00", ["CI"]) == "+2250700000000"


@pytest.mark.parametrize("typed, code", [("", "PHONE_REQUIRED"), ("+225 07 00 00 00 00", "PHONE_COUNTRY"),
                                         ("12", "PHONE_INVALID"), ("0700 000 123 1234 5678", "PHONE_INVALID"),
                                         ("0700abc123", "PHONE_INVALID"), ("1234", "PHONE_INVALID")])
def test_wrong_numbers_are_refused_before_soncopay(typed, code):
    with pytest.raises(smm.MobileMoneyError) as caught:
        smm.normalize_phone(typed, ["UG"])
    assert caught.value.code == code


def test_a_local_number_needs_its_country_code_when_the_operator_country_is_unknown():
    with pytest.raises(smm.MobileMoneyError):
        smm.normalize_phone("0700000123", [])
    assert smm.normalize_phone("+256700000123", []) == "+256700000123"


def test_numbers_are_masked():
    assert smm.mask_phone("+256700000123") == "+256 ••••• 123"
    assert smm.mask_phone("12") is None
    assert smm.phone_hint(["UG"]) == {"dial_code": "+256", "phone_example": "+256 7XX XXX XXX"}
    assert smm.phone_hint(["UG", "KE"]) == {"dial_code": None, "phone_example": None}


# ===========================================================================
# 2. Member steps from SoncoPay's answer
# ===========================================================================

@pytest.mark.parametrize("payment, stage", [
    ({"status": "new"}, "awaiting_phone"),
    ({"status": "new", "next_action": {"type": "choose_method"}, "last_error": {"code": "declined"}}, "declined"),
    ({"status": "waiting", "next_action": {"type": "approve_on_phone"}}, "awaiting_authorization"),
    ({"status": "waiting", "next_action": {"type": "redirect", "url": "https://op.example"}}, "awaiting_customer"),
    ({"status": "confirming"}, "processing"),
    ({"status": "paid"}, "successful"),
    ({"status": "expired"}, "expired"),
    ({"status": "failed"}, "failed"),
    ({"status": "refunded"}, "refunded"),
    ({"status": "underpaid"}, "pending_verification"),
    ({"status": "something_new"}, "pending_verification"),
])
def test_the_member_step_follows_soncopay(payment, stage):
    assert smm.stage_of(payment) == stage


def test_the_view_never_holds_a_full_number_or_a_crypto_address():
    shown = smm.view({"status": "waiting", "pay_address": "0xabc", "next_action": {
        "type": "approve_on_phone", "phone": "+256700000123", "amount": "37500", "currency": "ugx"}})
    assert shown["phone_masked"] == "+256 ••••• 123" and "700000123" not in json.dumps(shown)
    assert (shown["pay_amount"], shown["pay_currency"]) == ("37500", "UGX") and "0xabc" not in json.dumps(shown)
    assert smm.view({"status": "waiting", "next_action": {"type": "redirect", "url": "http://x"}})["operator_url"] is None


# ===========================================================================
# 3. Quote and request through the API
# ===========================================================================

def test_the_quote_is_soncopays_own_figure(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    shown = client.get(QUOTE.format(dep.id), headers=bearer(buyer))
    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert body["quote"] == {"currency": "UGX", "payer_total": "37500", "pay_amount": "36950", "operator_fee": "550",
                             "operator_fee_percent": "1.5", "service_fee": "0.10",
                             "expires_at": fake.payments[dep.external_payment_id]["expires_at"]}
    assert (body["price_amount"], body["price_currency"], body["dial_code"]) == ("50.00", "USD", "+256")
    assert fake.chosen == []                                       # a quote sends nothing to the phone


def test_one_request_reaches_the_phone_and_a_second_click_sends_nothing(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    first = ask(client, buyer, dep)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["sent"] is True and body["mobile_money"]["stage"] == "awaiting_authorization"
    assert body["mobile_money"]["phone_masked"] == "+256 ••••• 123" and "700000123" not in first.text
    assert fake.chosen == [{"method": "mobile_money", "code": "airtel_ug", "phone": "+256700000123",
                            "return_url": scp.return_url(dep.id)}]
    again = ask(client, buyer, dep)
    assert again.status_code == 200 and again.json()["sent"] is False and len(fake.chosen) == 1
    db.expire_all()
    row = db.get(Deposit, dep.id)
    assert row.status == DepositStatus.PENDING and row.provider_status == "waiting"
    assert "700000123" not in json.dumps({c.name: str(getattr(row, c.name)) for c in row.__table__.columns})


def test_the_operator_is_sent_when_soncopay_requires_one(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer, method="mm:mtn_ci", key="k-ci")
    answer = ask(client, buyer, dep, phone="07 00 00 00 00", total="6100", currency="XOF")
    assert answer.status_code == 200, answer.text
    assert fake.chosen[0]["operator"] == "MTN" and fake.chosen[0]["phone"] == "+2250700000000"


def test_a_changed_amount_must_be_confirmed_again(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    fake.total = "38000"
    refused = ask(client, buyer, dep, total="37500")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "QUOTE_CHANGED"
    assert refused.json()["detail"]["quote"]["payer_total"] == "38000" and fake.chosen == []
    assert ask(client, buyer, dep, total="38000").status_code == 200 and len(fake.chosen) == 1


def test_a_wrong_number_never_reaches_soncopay(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    before = list(fake.calls)
    refused = ask(client, buyer, dep, phone="+225 07 00 00 00 00")
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "PHONE_COUNTRY"
    assert fake.chosen == [] and not [c for c in fake.calls[len(before):] if c[0] == "POST"]


def test_a_declined_request_can_be_sent_again(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    assert ask(client, buyer, dep).status_code == 200
    # Documented: a declined request puts the payment back to `new` with last_error and choose_method.
    fake.set(dep.external_payment_id, status="new", last_error={"code": "declined_by_payer"},
             next_action={"type": "choose_method"})
    shown = client.get(f"/api/v1/payments/check-status/{dep.id}", headers=bearer(buyer)).json()
    assert shown["mobile_money"]["stage"] == "declined" and shown["is_confirmed"] is False
    assert ask(client, buyer, dep).json()["sent"] is True and len(fake.chosen) == 2


def test_no_answer_is_not_resent_blindly(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    fake.drop_choose = True
    lost = ask(client, buyer, dep)
    assert lost.status_code == 503 and lost.json()["detail"]["code"] == "REQUEST_UNCONFIRMED"
    db.expire_all()
    assert db.get(Deposit, dep.id).status == DepositStatus.PENDING          # never failed on a lost answer


@pytest.mark.parametrize("http, code, ours", [(422, "phone_invalid", "PHONE_REJECTED"),
                                              (403, "method_disabled", "PROVIDER_REFUSED")])
def test_a_refused_request_says_so_and_charges_nothing(client, ledger, fake, buyer, http, code, ours):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    fake.choose_status, fake.choose_code = http, code
    refused = ask(client, buyer, dep)
    assert refused.json()["detail"]["code"] == ours and "synthetic" not in refused.text
    db.expire_all()
    assert db.get(Deposit, dep.id).status == DepositStatus.PENDING


def test_only_the_member_s_own_mobile_money_payment(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    other = member(db, "stranger", wallet=None)
    assert ask(client, other, dep).status_code == 404
    assert client.get(QUOTE.format(dep.id), headers=bearer(other)).status_code == 404
    crypto = deposit_of(db, client.post(CREATE, headers={**bearer(buyer), "Idempotency-Key": "k-usdt"},
                                        json={"amount": 50.0, "currency": "usd", "product_code": "annual_membership"}))
    assert ask(client, buyer, crypto).json()["detail"]["code"] == "NOT_MOBILE_MONEY"
    assert fake.chosen == []


def test_paid_after_approval_confirms_once_through_the_usual_path(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    assert ask(client, buyer, dep).status_code == 200
    fake.set(dep.external_payment_id, status="paid", asset="UGX", network=None, method="mobile_money",
             next_action=None)
    for _ in range(2):
        shown = client.get(f"/api/v1/payments/check-status/{dep.id}", headers=bearer(buyer)).json()
        assert shown["is_confirmed"] is True
    assert ask(client, buyer, dep).status_code == 409                      # paid: nothing more is sent
    assert len(fake.chosen) == 1
    assert db.query(AffiliateCommission).filter(AffiliateCommission.deposit_id == dep.id).count() == 1


def test_a_closed_payment_sends_nothing(client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer)
    fake.set(dep.external_payment_id, status="expired")
    client.get(f"/api/v1/payments/check-status/{dep.id}", headers=bearer(buyer))
    refused = ask(client, buyer, dep)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "PAYMENT_CLOSED"
    assert fake.chosen == []


# ===========================================================================
# 4. The same order with another method (Back, then another choice in the dialog)
# ===========================================================================

def test_the_same_idempotency_key_with_another_method_is_refused_not_answered_with_the_first(
        client, ledger, fake, buyer):
    db = ledger
    configure(db)
    dep = mobile_purchase(client, db, fake, buyer, key="k-back")
    other = client.post(CREATE, headers={**bearer(buyer), "Idempotency-Key": "k-back"},
                        json={"amount": 50.0, "currency": "usd", "product_code": "annual_membership",
                              "payment_method": "usdt_bsc"})
    assert other.status_code == 409                                  # never the Airtel order shown as USDT
    same = client.post(CREATE, headers={**bearer(buyer), "Idempotency-Key": "k-back"},
                       json={"amount": 50.0, "currency": "usd", "product_code": "annual_membership",
                             "payment_method": "mm:airtel_ug"})
    assert same.status_code == 200 and same.json()["deposit_id"] == dep.id
    assert db.query(Deposit).count() == 1
