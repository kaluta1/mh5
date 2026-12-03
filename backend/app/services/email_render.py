"""Event -> (subject, html, text) rendering for the outbox worker (EMAIL-1).

A delivery is rendered ONCE, when it is first about to be sent, from the small
encrypted context stored with it and from the application state at that
moment. The outbox worker then keeps that exact message with the delivery
(email_outbox): another attempt for the same delivery sends it again and never
renders a second time, so nothing that changes afterwards (the entry, the
account, the language, the templates, the settings, the date) can change it.

One-time links (email verification, password reset) are the exception to
"keep the message": the credential must never be stored. The renderer writes
LINK_CREDENTIAL where it belongs; `link_credential` issues the credential for
each attempt, and it is the delivery's own (app.services.auth_tokens), so it is
the same value every time. Only its digest is stored. Templates are source
controlled; every dynamic value is escaped by the template helpers.
"""
from __future__ import annotations

from typing import Callable, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.core.public_urls import public_site_base
from app.services import email_templates as tpl
from app.services.email_events import TEST_EMAIL_KEY, EmailEvent

Rendered = Tuple[str, str, Optional[str]]

# What a rendered message carries in place of a one-time credential. It is
# replaced only for the events that have one (link_credential), and their
# templates take no value from a member, so nobody can plant it in a message.
LINK_CREDENTIAL = "MH5-ONE-TIME-LINK-CREDENTIAL"


class RenderError(Exception):
    """The delivery can no longer be rendered (e.g. the account is gone)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _simple(lang: str, title: str, paragraphs, *, button_text: Optional[str] = None,
            button_url: Optional[str] = None, subject: Optional[str] = None) -> Rendered:
    """Layout for messages without a dedicated template. `paragraphs` are plain
    strings; they are escaped here."""
    content = "".join(f'<p style="margin: 0 0 16px 0;">{tpl.esc_multiline(p)}</p>' for p in paragraphs if p)
    html = tpl.get_base_email_template(lang=lang, title=title, content=content, button_text=button_text,
                                       button_url=button_url)
    lines = [title, ""] + [str(p) for p in paragraphs if p]
    if button_url:
        lines += ["", str(button_url)]
    lines += ["", f"© {tpl.current_year()} MyHigh5."]
    return subject or title, html, "\n".join(lines) + "\n"


def _user(db: Session, user_id: Optional[int]):
    from app.models.user import User

    user = db.query(User).filter(User.id == user_id).first() if user_id else None
    if user is None or not user.is_active:
        raise RenderError("recipient_gone")
    return user


def _one_time_link(path: str) -> str:
    """The link of a one-time credential, with LINK_CREDENTIAL where the
    credential goes (see link_credential).

    The credential rides in the URL FRAGMENT: a browser never sends a
    fragment to a server, so it is absent from nginx/application access logs,
    from proxies and from the Referer header. The page reads it, removes it
    from the address bar and exchanges it over POST (see the frontend pages
    /verify-email and /reset-password)."""
    return f"{public_site_base()}{path}#token={LINK_CREDENTIAL}"


def _recipient_account(db: Session, to: str, user_id: Optional[int]):
    """The active account this email was queued for, provided the address is
    still that account's address."""
    user = _user(db, user_id)
    if (user.email or "").strip().lower() != (to or "").strip().lower():
        raise RenderError("recipient_changed")
    return user


def _link_account(db: Session, to: str, user_id: Optional[int], purpose: str):
    """The account a one-time link may still be mailed to."""
    from app.models.auth_security import PURPOSE_EMAIL_VERIFICATION

    user = _recipient_account(db, to, user_id)
    if purpose == PURPOSE_EMAIL_VERIFICATION and user.email_verified:
        raise RenderError("already_verified")       # nothing left to verify: no email, no credential
    return user


def _verification(db: Session, to: str, user_id: Optional[int], ctx: dict, lang: str) -> Rendered:
    from app.models.auth_security import PURPOSE_EMAIL_VERIFICATION
    from app.services import auth_tokens

    _link_account(db, to, user_id, PURPOSE_EMAIL_VERIFICATION)
    minutes = int(auth_tokens.lifetime(PURPOSE_EMAIL_VERIFICATION).total_seconds() // 60)
    return tpl.get_verify_email(lang, _one_time_link("/verify-email"), minutes,
                                new_account=bool(ctx.get("new_account")))


def _welcome(db: Session, to: str, user_id: Optional[int], ctx: dict, lang: str) -> Rendered:
    _recipient_account(db, to, user_id)
    return tpl.get_welcome_email(lang, f"{public_site_base()}/dashboard")


def _password_reset(db: Session, to: str, user_id: Optional[int], ctx: dict, lang: str) -> Rendered:
    from app.models.auth_security import PURPOSE_PASSWORD_RESET
    from app.services import auth_tokens

    _link_account(db, to, user_id, PURPOSE_PASSWORD_RESET)
    minutes = int(auth_tokens.lifetime(PURPOSE_PASSWORD_RESET).total_seconds() // 60)
    return tpl.get_password_reset_email(lang, _one_time_link("/reset-password"), minutes,
                                        existing_account=bool(ctx.get("existing_account")))


def _password_changed(db: Session, to: str, user_id: Optional[int], ctx: dict, lang: str) -> Rendered:
    return tpl.get_password_change_security_email(lang, f"{public_site_base()}/contact", ctx.get("ip_address"), None)


def _guardian_request(db: Session, to: str, user_id: Optional[int], ctx: dict, lang: str) -> Rendered:
    # The single-use token rides in the URL fragment, which browsers never send
    # to a server. No password, DOB or age: only the chosen username.
    link = f"{public_site_base()}/guardian/consent#token={ctx['token']}"
    who = ctx.get("username") or "a young person"
    return _simple("en", "Parent or guardian approval requested", [
        f"Someone using the username {who} asked to create a MyHigh5 account and named you as their parent "
        "or legal guardian.",
        "If this is correct, you can review the request and choose exactly what you consent to. If you do not "
        "recognise this request, you can decline it or simply ignore this email.",
        "This link can be used once and expires automatically.",
    ], button_text="Review the request", button_url=link, subject="MyHigh5: parent or guardian approval requested")


def _guardian_completion(db: Session, to: str, user_id: Optional[int], ctx: dict, lang: str) -> Rendered:
    link = f"{public_site_base()}/register/complete#token={ctx['token']}"
    return _simple("en", "Finish creating your account", [
        "Your parent or guardian approval for your MyHigh5 account request has been recorded and verified.",
        "This link can be used once and expires automatically.",
    ], button_text="Finish creating your account", button_url=link,
        subject="MyHigh5: finish creating your account")


def _kyc_approved(db, to, user_id, ctx, lang) -> Rendered:
    return tpl.get_kyc_approved_email(lang)


def _kyc_rejected(db, to, user_id, ctx, lang) -> Rendered:
    return tpl.get_kyc_rejected_email(lang, ctx.get("reason"))


def _kyc_action_required(db, to, user_id, ctx, lang) -> Rendered:
    """Identity accepted, proof of address still expected. Not sent if the
    verification has moved on since the email was queued."""
    from app.models.kyc import KYCStatus, KYCVerification

    user = _recipient_account(db, to, user_id)
    latest = (db.query(KYCVerification).filter(KYCVerification.user_id == user.id)
              .order_by(KYCVerification.id.desc()).first())
    if latest is None or latest.status != KYCStatus.PENDING_PROOF_OF_ADDRESS:
        raise RenderError("state_changed")
    return tpl.get_status_email(lang, "kyc_action", button_key="kyc_action_button",
                                button_url=f"{public_site_base()}/dashboard/kyc")


# ---- contest entry status (EMAIL-3) -----------------------------------------
# The email is rendered when it is first SENT, from the entry's state at that
# moment. If the state it was queued for is no longer true, it is not sent at
# all. A later attempt for the same delivery repeats that first message.

def _entry(db: Session, to: str, user_id: Optional[int], ctx: dict):
    from app.models.contest import Contest
    from app.models.contest_eligibility import ContestEntrySafety
    from app.models.contests import Contestant

    _recipient_account(db, to, user_id)
    try:
        contestant_id = int(ctx.get("contestant_id"))
    except (TypeError, ValueError):
        raise RenderError("entry_missing")
    contestant = db.query(Contestant).filter(Contestant.id == contestant_id).first()
    if contestant is None or getattr(contestant, "is_deleted", False):
        raise RenderError("entry_gone")
    row = db.query(ContestEntrySafety).filter(ContestEntrySafety.contestant_id == contestant_id).first()
    owner_id = (row.submitted_by_user_id if row is not None else None) or contestant.user_id
    if owner_id != user_id:
        raise RenderError("recipient_changed")
    contest_id = (row.contest_id if row is not None else None) or contestant.contest_id
    contest = db.query(Contest).filter(Contest.id == contest_id).first() if contest_id else None
    title = (contestant.title or "").strip() or f"#{contestant.id}"
    return contestant, row, title, (getattr(contest, "name", None) or "MyHigh5")


def _entry_email(prefix: str, expected):
    """Renderer for one entry status. `expected(contestant, row)` says whether
    the entry is still in the state the email announces."""
    def renderer(db, to, user_id, ctx, lang) -> Rendered:
        contestant, row, title, contest_name = _entry(db, to, user_id, ctx)
        if not expected(contestant, row):
            raise RenderError("state_changed")
        return tpl.get_status_email(lang, prefix, entry=title, contest=contest_name, note_key=f"{prefix}_note",
                                    button_key="entries_button",
                                    button_url=f"{public_site_base()}/dashboard/my-applications")
    return renderer


def _is_public(contestant, row) -> bool:
    return row is not None and row.exposure_status == "PUBLIC"


def _is_held(contestant, row) -> bool:
    return row is not None and row.exposure_status == "HELD"


def _is_removed(contestant, row) -> bool:
    return (row is not None and row.exposure_status == "BLOCKED") or (contestant.verification_status or "") == "rejected"


def _update_wanted(contestant, row) -> bool:
    return row is None or row.exposure_status in ("PUBLIC", "HELD")


def _link_dead(contestant, row) -> bool:
    return (contestant.verification_status or "") == "creative_unavailable"


def _payment_confirmed(db, to, user_id, ctx, lang) -> Rendered:
    return tpl.get_payment_confirmation_email(lang, ctx.get("amount", ""), ctx.get("product", ""),
                                              ctx.get("reference", ""), ctx.get("date", ""))


def _payout_wallet_confirmation(db, to, user_id, ctx, lang) -> Rendered:
    """Confirmation link of a payout wallet change (dual cashout). The link is
    single-use, expires, is bound to the wallet and network named here, and is
    accepted only from the signed-in account it was issued to. Its token rides
    in the URL fragment, like the other one-time links."""
    from urllib.parse import quote

    _recipient_account(db, to, user_id)
    token = str(ctx.get("link_credential") or "")
    if not token:
        raise RenderError("no_credential")
    url = f"{public_site_base()}/payout-wallet/confirm#token={quote(token, safe='')}"
    return _simple("en", "Confirm your payout wallet", [
        f"A request was made to set the payout wallet of your MyHigh5 account to {ctx.get('wallet', '')} "
        f"on {ctx.get('network', '')}.",
        "If you made this request, sign in and confirm it with the button below. The link works once and "
        f"expires in {int(ctx.get('minutes') or 60)} minutes.",
        "After you confirm, MyHigh5 reviews the wallet. Payouts to it start once it is approved and a security "
        "hold has passed.",
        "If you did not make this request, do not confirm it and change your account password now. Your "
        "current payout wallet stays as it is.",
    ], button_text="Confirm payout wallet", button_url=url, subject="Confirm your MyHigh5 payout wallet")


def _wallet_page() -> str:
    return f"{public_site_base()}/dashboard/wallet"


def _commission_wallet_missing(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    count, total = int(ctx.get("count") or 1), ctx.get("total", "")
    earned = (f"You earned a new commission of ${total}." if count == 1
              else f"You earned {count} new commissions totalling ${total}.")
    ask = ("Your payout wallet was not approved. Add a valid USDT BEP20 (BNB Smart Chain) wallet so your "
           "commissions can be paid." if ctx.get("rejected") else
           "To receive it, add your USDT BEP20 (BNB Smart Chain) wallet in your account.")
    return _simple("en", "You earned a commission", [
        earned,
        "It is available and waits for your payout wallet. Nothing is paid until a wallet is set up and "
        "approved by MyHigh5.",
        ask,
        "Each commission is then paid automatically, on its own, to your approved wallet.",
    ], button_text="Set up payout wallet", button_url=_wallet_page(), subject="You earned a MyHigh5 commission")


def _wallet_submitted(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    return _simple("en", "Payout wallet submitted", [
        f"Your payout wallet {ctx.get('wallet', '')} on {ctx.get('network', '')} was submitted for approval.",
        ("This replaces your previous payout wallet. Automatic payouts are paused until the new wallet is "
         "approved, confirmed with SoncoPay and its 24-hour waiting period is over. Your commissions are kept."
         if ctx.get("changed") else ""),
        "MyHigh5 reviews every new wallet and every change before anything is paid to it. You will receive "
        "an email with the decision.",
        "If you did not make this change, change your account password now and contact support.",
    ], button_text="View payout wallet", button_url=_wallet_page(), subject="Your MyHigh5 payout wallet was submitted")


def _wallet_approved(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    return _simple("en", "Payout wallet approved", [
        f"Your payout wallet {ctx.get('wallet', '')} on {ctx.get('network', '')} was approved.",
        "Your available commissions are now paid automatically to this wallet, each one separately. You will "
        "receive an email when each payout is completed.",
        "If you did not set this wallet, change your account password now and contact support.",
    ], button_text="View payouts", button_url=_wallet_page(), subject="Your MyHigh5 payout wallet was approved")


def _wallet_rejected(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    reason = str(ctx.get("reason") or "").strip()
    return _simple("en", "Payout wallet not approved", [
        f"Your payout wallet {ctx.get('wallet', '')} on {ctx.get('network', '')} was not approved.",
        f"Reason: {reason}" if reason else "",
        "Nothing is paid to this wallet. Your commissions stay available. Submit a valid USDT BEP20 wallet "
        "from your account.",
    ], button_text="Update payout wallet", button_url=_wallet_page(), subject="Your MyHigh5 payout wallet was not approved")


def _payout_completed(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    received = ctx.get("received")
    return _simple("en", "Payout completed", [
        f"Your commission payout of ${ctx.get('amount', '')} was completed.",
        f"Amount received after the network fee: {received} USDT." if received else "",
        f"Transaction: {ctx.get('tx_hash')}" if ctx.get("tx_hash") else "",
    ], button_text="View transaction" if ctx.get("explorer_url") else "View payouts",
        button_url=ctx.get("explorer_url") or _wallet_page(), subject="Your MyHigh5 payout was completed")


def _payout_failed(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    if ctx.get("kind") == "DELAYED":
        return _simple("en", "Payout delayed", [
            f"Your commission payout of ${ctx.get('amount', '')} is taking longer than usual.",
            "It is being checked with the payment provider. It is never sent twice; you will receive an email "
            "when it is completed.",
        ], button_text="View payouts", button_url=_wallet_page(), subject="Your MyHigh5 payout is delayed")
    return _simple("en", "Payout not completed", [
        f"Your commission payout of ${ctx.get('amount', '')} could not be completed.",
        "Nothing was paid. The commission stays available in your account and is paid again automatically "
        "once the issue is resolved. Check that your payout wallet is correct.",
    ], button_text="View payouts", button_url=_wallet_page(), subject="Your MyHigh5 payout was not completed")


_STATUS_TEXT = {
    # SoncoPay destination (owner payout policy): registration -> SoncoPay confirmation -> 24 hours.
    "DESTINATION_AWAITING_CONFIRMATION": ("Payout wallet waiting for SoncoPay confirmation", [
        "Your approved payout wallet {wallet} was registered with our payout provider SoncoPay and is waiting "
        "for its confirmation.",
        "Nothing is paid before the confirmation and the 24-hour security waiting period that follows it. "
        "Your commissions are kept."]),
    "DESTINATION_WAITING_PERIOD": ("Payout wallet confirmed: 24-hour waiting period", [
        "Your payout wallet {wallet} is confirmed. For your security, the first payout to it is possible from "
        "{payable_from} (UTC).",
        "Eligible commissions are paid automatically after that time."]),
    "DESTINATION_SUSPENDED": ("Payouts to your wallet are suspended", [
        "Payouts to your wallet {wallet} are suspended. Your earnings are kept and nothing is lost.",
        "Please contact support."]),
    "KYC_NOT_APPROVED": ("Identity verification needed for payouts", [
        "You have ${amount} in commissions ready for payout, but payouts are made only to members whose identity "
        "verification (KYC) is approved.",
        "Complete your verification from your account; your commissions are kept."]),
    "PROVIDER_REVIEW_REQUIRED": ("Payout waiting for review", [
        "Your payout of ${amount} is above the amount our payout provider sends automatically and needs a "
        "manual review first. You will receive an email when it is completed."]),
    "AWAITING_PAYOUT": ("Commission waiting for payout", [
        "You have ${amount} in commissions that reached the payout minimum and is waiting to be paid "
        "automatically to your approved wallet. Nothing is required from you."]),
}


def _payout_status(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    title, lines = _STATUS_TEXT.get(str(ctx.get("kind") or ""), _STATUS_TEXT["AWAITING_PAYOUT"])
    values = {"wallet": ctx.get("wallet") or "", "payable_from": ctx.get("payable_from") or "",
              "amount": ctx.get("amount") or ""}
    return _simple("en", title, [line.format(**values) for line in lines], button_text="View payouts",
                   button_url=_wallet_page(), subject=f"MyHigh5: {title.lower()}")


_ADVERTISING_TEXT = {
    "SUBMITTED": ("Campaign submitted for review", [
        "Your campaign \"{campaign}\" was submitted. Its budget is reserved in the campaign at the price fixed "
        "at submission. An administrator reviews the campaign and its creatives before anything is shown."]),
    "APPROVED": ("Campaign approved", [
        "Your campaign \"{campaign}\" was approved. It serves between its start and end dates, and you are "
        "charged only for valid, viewable impressions."]),
    "REJECTED": ("Campaign rejected", [
        "Your campaign \"{campaign}\" was not approved. Reason: {note}",
        "The unspent budget returns to your advertiser credit."]),
    "CHANGES_REQUESTED": ("Changes requested for your campaign", [
        "An administrator asked for changes to your campaign \"{campaign}\": {note}",
        "Edit the campaign and submit it again. Its budget stays reserved; cancelling returns it to your credit."]),
    "PAUSED": ("Campaign paused", ["Your campaign \"{campaign}\" was paused by an administrator. {note}"]),
    "RESUMED": ("Campaign resumed", ["Your campaign \"{campaign}\" is serving again."]),
    "COMPLETED": ("Campaign completed", [
        "Your campaign \"{campaign}\" has ended. Any unspent budget returns to your advertiser credit."]),
    "BUDGET_EXHAUSTED": ("Campaign budget used", [
        "Your campaign \"{campaign}\" has used its budget and stopped serving."]),
    "BUDGET_LOW": ("Campaign budget almost used", [
        "Your campaign \"{campaign}\" has used at least 80% of its budget. It stops serving automatically when "
        "the budget is used; it is never charged beyond its budget."]),
    "CANCELLED": ("Campaign cancelled", [
        "Your campaign \"{campaign}\" was cancelled before it served. Any budget reserved for it is back in your "
        "advertiser credit."]),
    "SHARE_RELEASED": ("Advertising revenue share released", [
        "Your {role_text} advertising revenue share of ${amount} for {period} was finalized and released. "
        "Payout rules (verified identity, approved payout wallet, minimum amount) apply."]),
}


def _advertising_update(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    kind = str(ctx.get("kind") or "")
    title, lines = _ADVERTISING_TEXT.get(kind, _ADVERTISING_TEXT["SUBMITTED"])
    values = {"campaign": ctx.get("campaign") or "", "note": ctx.get("note") or "", "amount": ctx.get("amount") or "",
              "period": ctx.get("period") or "",
              "role_text": "direct sponsor" if ctx.get("role") == "SPONSOR" else "creative"}
    page = "/dashboard/ad-earnings" if kind == "SHARE_RELEASED" else "/dashboard/advertise"
    return _simple("en", title, [line.format(**values) for line in lines],
                   button_text="View earnings" if kind == "SHARE_RELEASED" else "View campaigns",
                   button_url=f"{public_site_base()}{page}", subject=f"MyHigh5: {title.lower()}")


_WALLET_TEXT = {
    "COMPLETED": ("Payment with your earnings completed", [
        "You paid {amount} USD for {product} x{quantity} with your MyHigh5 commission earnings (reference {reference}).",
        "No card or crypto payment was made; the amount was taken from your available earnings."]),
    "FAILED": ("Payment with your earnings did not go through", [
        "Your payment for {product} x{quantity} with your MyHigh5 earnings was not completed ({failure_code}). "
        "Nothing was taken from your earnings."]),
    "REFUNDED": ("Payment with your earnings refunded", [
        "Your payment {reference} of {amount} USD was refunded. The amount is available in your earnings again."]),
    "REFUND_REVIEW": ("Refund under review", [
        "The refund of your payment {reference} needs a manual review. We will contact you."]),
}


def _wallet_payment(db, to, user_id, ctx, lang) -> Rendered:
    _recipient_account(db, to, user_id)
    title, lines = _WALLET_TEXT.get(str(ctx.get("kind") or ""), _WALLET_TEXT["COMPLETED"])
    values = {k: ctx.get(k) if ctx.get(k) is not None else "" for k in
              ("amount", "product", "quantity", "reference", "failure_code")}
    return _simple("en", title, [line.format(**values) for line in lines], button_text="View your earnings",
                   button_url=_wallet_page(), subject=f"MyHigh5: {title.lower()}")


def _invitation(db, to, user_id, ctx, lang) -> Rendered:
    code = ctx.get("referral_code", "")
    from urllib.parse import quote

    return tpl.get_invitation_email(lang, ctx.get("inviter_name", ""), code,
                                    f"{public_site_base()}/r/{quote(str(code), safe='')}", ctx.get("message"))


def _content_report(db, to, user_id, ctx, lang) -> Rendered:
    report_id = ctx.get("report_id")
    return tpl.get_contestant_report_email(
        lang=lang, contestant_title=ctx.get("contestant_title", ""),
        contestant_author_name=ctx.get("author_name", ""), contest_name=ctx.get("contest_name", ""),
        reporter_name=ctx.get("reporter_name", ""), reason=ctx.get("reason", ""),
        description=ctx.get("description") or "", report_id=report_id,
        admin_url=f"{public_site_base()}/admin/reports/{int(report_id)}" if report_id is not None else None)


_CONTACT_CATEGORIES = {"general": "General help", "billing": "Billing", "account": "Account",
                       "technical": "Technical support", "partnership": "Partnership", "other": "Other"}


def _contact_message(db, to, user_id, ctx, lang) -> Rendered:
    category = _CONTACT_CATEGORIES.get(ctx.get("category"), ctx.get("category") or "")
    subject = str(ctx.get("subject") or "").replace("\r", " ").replace("\n", " ")
    return _simple("en", "New contact message", [
        f"Name: {ctx.get('name', '')}",
        f"Email: {ctx.get('email', '')}",
        f"Category: {category}",
        f"Subject: {subject}",
        f"Message:\n{ctx.get('message', '')}",
        "This message was sent from the MyHigh5 contact form.",
    ], subject=f"[MyHigh5 Contact] {subject}"[:200])


def _contact_confirmation(db, to, user_id, ctx, lang) -> Rendered:
    return tpl.get_contact_confirmation_email(lang, ctx.get("name", ""), ctx.get("subject", ""),
                                              ctx.get("category", ""), ctx.get("message", ""))


def _newsletter(db, to, user_id, ctx, lang) -> Rendered:
    return tpl.get_newsletter_subscription_email(lang, None)


def _test_email(db, to, user_id, ctx, lang) -> Rendered:
    return _simple("en", "MyHigh5 test email", [
        "This is a TEST message sent from Admin > Email Settings to check the email configuration.",
        "It is not related to any account activity. No action is needed.",
    ], subject="[TEST] MyHigh5 email configuration test")


RENDERERS: Dict[str, Callable[..., Rendered]] = {
    EmailEvent.AUTH_EMAIL_VERIFICATION.value: _verification,
    EmailEvent.AUTH_WELCOME.value: _welcome,
    EmailEvent.AUTH_PASSWORD_RESET.value: _password_reset,
    EmailEvent.AUTH_PASSWORD_CHANGED.value: _password_changed,
    EmailEvent.GUARDIAN_CONSENT_REQUEST.value: _guardian_request,
    EmailEvent.GUARDIAN_REGISTRATION_COMPLETION.value: _guardian_completion,
    EmailEvent.KYC_APPROVED.value: _kyc_approved,
    EmailEvent.KYC_REJECTED.value: _kyc_rejected,
    EmailEvent.KYC_ACTION_REQUIRED.value: _kyc_action_required,
    EmailEvent.CONTEST_NOMINATION_PUBLISHED.value: _entry_email("nomination_published", _is_public),
    EmailEvent.CONTEST_NOMINATION_ACTION_REQUIRED.value: _entry_email("nomination_action", _update_wanted),
    EmailEvent.CONTEST_NOMINATION_REMOVED.value: _entry_email("nomination_removed", _is_removed),
    EmailEvent.CONTEST_PARTICIPATION_PENDING_REVIEW.value: _entry_email("participation_pending", _is_held),
    EmailEvent.CONTEST_PARTICIPATION_PUBLISHED.value: _entry_email("participation_published", _is_public),
    EmailEvent.CONTEST_PARTICIPATION_ACTION_REQUIRED.value: _entry_email("participation_action", _update_wanted),
    EmailEvent.CONTEST_PARTICIPATION_REJECTED.value: _entry_email("participation_rejected", _is_removed),
    EmailEvent.CONTEST_CREATIVE_UNAVAILABLE.value: _entry_email("creative_unavailable", _link_dead),
    EmailEvent.BILLING_PAYMENT_CONFIRMED.value: _payment_confirmed,
    EmailEvent.AFFILIATE_INVITATION.value: _invitation,
    EmailEvent.PAYOUT_WALLET_CONFIRMATION.value: _payout_wallet_confirmation,
    EmailEvent.PAYOUT_WALLET_SUBMITTED.value: _wallet_submitted,
    EmailEvent.PAYOUT_WALLET_APPROVED.value: _wallet_approved,
    EmailEvent.PAYOUT_WALLET_REJECTED.value: _wallet_rejected,
    EmailEvent.PAYOUT_COMPLETED.value: _payout_completed,
    EmailEvent.PAYOUT_FAILED.value: _payout_failed,
    EmailEvent.PAYOUT_STATUS_UPDATE.value: _payout_status,
    EmailEvent.BILLING_ADVERTISING_UPDATE.value: _advertising_update,
    EmailEvent.BILLING_WALLET_PAYMENT_UPDATE.value: _wallet_payment,
    EmailEvent.AFFILIATE_COMMISSION_EARNED.value: _commission_wallet_missing,
    EmailEvent.ADMIN_CONTENT_REPORT.value: _content_report,
    EmailEvent.ADMIN_CONTACT_MESSAGE.value: _contact_message,
    EmailEvent.SUPPORT_CONTACT_CONFIRMATION.value: _contact_confirmation,
    EmailEvent.SUPPORT_NEWSLETTER_CONFIRMATION.value: _newsletter,
    TEST_EMAIL_KEY: _test_email,
}


def has_renderer(event_key: str) -> bool:
    return event_key in RENDERERS


def _link_purposes() -> Dict[str, str]:
    from app.models.auth_security import PURPOSE_EMAIL_VERIFICATION, PURPOSE_PASSWORD_RESET

    return {EmailEvent.AUTH_EMAIL_VERIFICATION.value: PURPOSE_EMAIL_VERIFICATION,
            EmailEvent.AUTH_PASSWORD_RESET.value: PURPOSE_PASSWORD_RESET}


def link_credential(db: Session, *, event_key: str, to: str, user_id: Optional[int],
                    delivery_ref: str) -> Optional[str]:
    """The one-time credential of a delivery, for the attempt about to be made
    (None for an event without one).

    It is issued on EVERY attempt and never read back from storage: the value
    is derived from the delivery's own identity (auth_tokens.delivery_credential),
    so each attempt gets the same one and only its digest exists in the
    database. Unlike the message, the right to send it is checked each time:
    a link is not mailed again once the account or its address changed, the
    address was verified, or the link was used or replaced by a newer one."""
    from app.services import auth_tokens

    purpose = _link_purposes().get(event_key)
    if purpose is None:
        return None
    user = _link_account(db, to, user_id, purpose)
    try:
        return auth_tokens.issue(db, user, purpose, delivery_ref=delivery_ref)
    except auth_tokens.AuthTokenError as exc:
        # The link of this delivery was already used, or replaced by a newer one.
        raise RenderError(f"link_{exc.reason}") from None


def with_credential(value: Optional[str], credential: Optional[str]) -> Optional[str]:
    """`value` with the one-time credential in its place."""
    if value is None or credential is None:
        return value
    return value.replace(LINK_CREDENTIAL, credential)


def render(db: Session, *, event_key: str, to: str, user_id: Optional[int], context: Optional[dict], lang: str,
           support_email: Optional[str] = None) -> Rendered:
    renderer = RENDERERS.get(event_key)
    if renderer is None:
        raise RenderError("no_template")
    token = tpl.set_branding(support_email=support_email, logo_url=f"{public_site_base()}/logo.png")
    try:
        subject, html, text = renderer(db, to, user_id, context or {}, tpl.normalize_lang(lang))
    finally:
        tpl.reset_branding(token)
    # A subject is a header: never let a value break out of it.
    return str(subject).replace("\r", " ").replace("\n", " ").strip()[:250], html, text
