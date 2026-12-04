"""SONCOPAY_MOBILE_MONEY_ENABLED: the switch of MyHigh5's own mobile money phone-approval step (1f62511c).

OFF unless the server sets the literal "true" (the same pattern as INTERNAL_WALLET_PAYMENTS_ENABLED). The switch
controls ONLY the phone step:
  * OFF / unset: mobile money is exactly as in production 8f1f85b8: listed, created for that operator only,
    paid on SoncoPay's own page, confirmed by the webhook and the status checks, with the same answers (no new
    field). The quote and phone-request endpoints are refused with MOBILE_MONEY_DISABLED; nothing reaches a phone.
  * ON: the same hosted-page payment, plus the phone step (quote, one request to the phone, the member's step).
  * USDT (BEP20, TRC20) and card are unchanged either way.
The hosted-page mobile money tests of test_soncopay_payments.py are the 8f1f85b8 file unchanged and run with the
switch unset: they are the production baseline.

SoncoPay is a fake (httpx.MockTransport); every key, number and account is SYNTHETIC.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from app.core.config import settings
from app.models.affiliate import AffiliateCommission
from app.models.payment import Deposit, DepositStatus
from app.services import soncopay_client
from app.services import soncopay_mobile_money as smm
from app.services import soncopay_payments as scp
from tests.unit.test_admin_security_hardening import bearer, code_of
from tests.unit.test_dual_cashout import ledger, member, no_network  # noqa: F401
from tests.unit.test_new_business_model import world  # noqa: F401
from tests.unit.test_soncopay_mobile_money import AIRTEL_UG, QUOTE, URL, FakeMobileSonco, ask
from tests.unit.test_soncopay_payments import (  # noqa: F401
    MTN_BJ,
    ORANGE_CI,
    buy_with,
    buyer,
    card_row,
    configure,
    deposit_of,
    environment,
    post_webhook,
    status_after,
)

pytestmark = pytest.mark.unit

GATEWAY = "/api/v1/payments/checkout-gateway"
FLAG = "SONCOPAY_MOBILE_MONEY_ENABLED"
BACKEND = Path(__file__).resolve().parents[2]
# The member status answer of a SoncoPay payment in production 8f1f85b8 (soncopay_payments.status_payload).
PRODUCTION_STATUS_KEYS = {
    "deposit_id", "provider", "status", "payment_status", "payment_state", "is_confirmed", "order_id", "payment_id",
    "checkout_url", "invoice_url", "expires_at", "pay_address", "pay_amount", "pay_currency", "price_amount",
    "price_currency", "tx_hash", "payment_method", "payment_method_label"}


@pytest.fixture
def fake(monkeypatch):
    f = FakeMobileSonco()
    monkeypatch.setattr(soncopay_client, "_transport", lambda: httpx.MockTransport(f.handler))
    monkeypatch.setattr(soncopay_client, "_backoff", lambda *_a: 0)
    smm._locks.clear()
    from app.core import rate_limit

    rate_limit._buckets.clear()
    return f


def switch(monkeypatch, state: str):
    """off = False; unset = the server's own default (the variable is not set here); on = True."""
    if state == "unset":
        if FLAG in os.environ:
            pytest.skip(f"{FLAG} is set in this environment")
        return
    monkeypatch.setattr(settings, FLAG, state == "on")


def phone_calls(fake) -> list:
    return [c for c in fake.calls if c[1].startswith("/v1/payments/") and c[1].endswith(("/methods", "/method"))]


def refused_phone_step(client, buyer, dep, fake):
    quote = client.get(QUOTE.format(dep.id), headers=bearer(buyer))
    sent = client.post(URL.format(dep.id), headers=bearer(buyer),
                       json={"phone": "+229 90 00 00 01", "confirmed_total": "6100", "confirmed_currency": "XOF"})
    for answer in (quote, sent):
        assert answer.status_code == 409 and code_of(answer) == "MOBILE_MONEY_DISABLED"
        assert "not available" in answer.json()["detail"]["message"]
    assert fake.chosen == [] and phone_calls(fake) == []           # nothing asked of SoncoPay, nothing to a phone


# ===========================================================================
# 1. Unset = OFF; only the literal "true" switches it on
# ===========================================================================

def test_the_switch_is_off_unless_the_server_sets_true():
    script = (
        "import importlib, os, sys\n"
        "import app.core.config as c\n"
        "out = []\n"
        "for v in sys.argv[1:]:\n"
        f"    os.environ.pop('{FLAG}', None)\n"
        f"    if v != '<unset>': os.environ['{FLAG}'] = v\n"
        "    out.append(str(importlib.reload(c).settings." + FLAG + "))\n"
        "print(','.join(out))\n")
    values = ["<unset>", "", "false", "0", "1", "yes", "on", "true", " TRUE "]
    env = {k: v for k, v in os.environ.items() if k != FLAG}
    done = subprocess.run([sys.executable, "-c", script, *values], cwd=BACKEND, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip().splitlines()[-1].split(",") == [
        "False", "False", "False", "False", "False", "False", "False", "True", "True"]


def test_this_test_server_runs_with_the_switch_unset_and_off():
    if FLAG in os.environ:
        pytest.skip(f"{FLAG} is set in this environment")
    assert settings.SONCOPAY_MOBILE_MONEY_ENABLED is False and scp.mobile_money_enabled() is False


# ===========================================================================
# 2. OFF / unset: hosted-page mobile money exactly as in 8f1f85b8; the phone step refused
# ===========================================================================

@pytest.mark.parametrize("state", ["off", "unset"])
def test_off_hosted_page_mobile_money_is_listed_created_and_confirmed_as_in_production(
        client, ledger, fake, buyer, monkeypatch, state):
    db = ledger
    switch(monkeypatch, state)
    configure(db)
    fake.mobile_money = [MTN_BJ, ORANGE_CI]
    shown = client.get(GATEWAY, headers=bearer(buyer)).json()
    assert set(shown) == {"provider", "available", "methods"}      # the 8f1f85b8 answer, no new field
    assert [m["code"] for m in shown["methods"]] == ["usdt_bsc", "mm:mtn_bj", "mm:orange_ci"]
    created = buy_with(client, buyer, "mm:mtn_bj", "k-mm-off")
    assert created.status_code == 200, created.text
    dep = deposit_of(db, created)
    sent = fake.payments[dep.external_payment_id]["_body"]
    assert sent["methods"] == ["mtn_bj"] and "method" not in sent and "phone" not in sent   # SoncoPay's page asks
    assert created.json()["checkout_url"] == f"https://soncopay.com/pay/{dep.external_payment_id}"
    assert dep.crypto_currency == "mm:mtn_bj" and created.json()["payment_method"] == "mm:mtn_bj"
    row, waiting = status_after(client, db, fake, buyer, dep, status="waiting")
    assert row.status == DepositStatus.PENDING and set(waiting) == PRODUCTION_STATUS_KEYS
    assert waiting["checkout_url"] == created.json()["checkout_url"]
    refused_phone_step(client, buyer, dep, fake)
    fake.set(dep.external_payment_id, status="paid", asset="XOF", network=None)
    data = {"id": dep.external_payment_id, "order_id": dep.order_id}
    assert post_webhook(client, "payment.paid", data, delivery="dlv_off_1").status_code == 200
    assert post_webhook(client, "payment.paid", data, delivery="dlv_off_1").json().get("duplicate") is True
    db.expire_all()
    assert db.get(Deposit, dep.id).status == DepositStatus.VALIDATED
    assert len(db.query(AffiliateCommission).filter(AffiliateCommission.deposit_id == dep.id).all()) == 1
    _row, paid = status_after(client, db, fake, buyer, dep, status="paid", asset="XOF", network=None)
    assert paid["is_confirmed"] is True and set(paid) == PRODUCTION_STATUS_KEYS


@pytest.mark.parametrize("state", ["off", "unset"])
def test_off_the_phone_quote_and_request_are_refused(client, ledger, fake, buyer, monkeypatch, state):
    db = ledger
    switch(monkeypatch, state)
    configure(db)
    fake.mobile_money = [AIRTEL_UG]
    dep = deposit_of(db, buy_with(client, buyer, "mm:airtel_ug", "k-mm-phone-off"))
    refused_phone_step(client, buyer, dep, fake)
    _row, shown = status_after(client, db, fake, buyer, dep, status="new")
    assert "mobile_money_flow" not in shown and "mobile_money" not in shown


def test_off_a_refused_mobile_money_creation_is_retried_with_the_same_key_as_in_production(
        client, ledger, fake, buyer, monkeypatch):
    db = ledger
    switch(monkeypatch, "off")
    configure(db)
    fake.mobile_money = [MTN_BJ]
    fake.fail_create = 422
    assert buy_with(client, buyer, "mm:mtn_bj", "k-mm-retry").status_code == 502
    dep = db.query(Deposit).one()
    assert dep.status == DepositStatus.FAILED and dep.external_payment_id is None
    fake.fail_create = None
    again = buy_with(client, buyer, "mm:mtn_bj", "k-mm-retry")
    assert again.status_code == 200, again.text
    db.expire_all()
    assert db.query(Deposit).one().external_payment_id and len(fake.payments) == 1


@pytest.mark.parametrize("state", ["off", "on"])
def test_usdt_and_card_are_unchanged_whatever_the_switch(client, ledger, fake, buyer, monkeypatch, state):
    db = ledger
    switch(monkeypatch, state)
    configure(db)
    card_row(db)
    fake.card, fake.trc20 = True, True
    fake.mobile_money = [MTN_BJ]
    codes = [m["code"] for m in client.get(GATEWAY, headers=bearer(buyer)).json()["methods"]]
    assert codes == ["usdt_bsc", "usdt_trc20", "card", "mm:mtn_bj"]
    for method, key, wanted in (("usdt_bsc", "k-bsc", None), ("usdt_trc20", "k-trc", ["USDT:TRON"]),
                                ("card", "k-card", ["card"])):
        created = buy_with(client, buyer, method, key)
        assert created.status_code == 200, created.text
        dep = deposit_of(db, created)
        assert fake.payments[dep.external_payment_id]["_body"].get("methods") == wanted
        _row, payload = status_after(client, db, fake, buyer, dep, status="waiting")
        assert set(payload) == PRODUCTION_STATUS_KEYS and payload["payment_method"] == method


# ===========================================================================
# 3. ON: the hosted page still works, and the phone step is available as built
# ===========================================================================

def test_on_both_flows_the_phone_step_and_the_hosted_page(client, ledger, fake, buyer, monkeypatch):
    db = ledger
    switch(monkeypatch, "on")
    configure(db)
    fake.mobile_money = [AIRTEL_UG]
    shown = client.get(GATEWAY, headers=bearer(buyer)).json()
    assert shown["mobile_money_enabled"] is True and "mm:airtel_ug" in [m["code"] for m in shown["methods"]]

    # Phone step: quote, ONE request to the phone, the member's step in the status answer.
    phone_dep = deposit_of(db, buy_with(client, buyer, "mm:airtel_ug", "k-mm-on-phone"))
    _row, status = status_after(client, db, fake, buyer, phone_dep, status="new")
    assert status["mobile_money_flow"] is True and "stage" in status["mobile_money"]
    assert client.get(QUOTE.format(phone_dep.id), headers=bearer(buyer)).status_code == 200
    sent = ask(client, buyer, phone_dep)
    assert sent.status_code == 200, sent.text
    assert len(fake.chosen) == 1 and fake.chosen[0]["phone"] == "+256700000123"

    # Hosted page: the same payment kind paid on SoncoPay's page without the phone step, confirmed once.
    hosted = buy_with(client, buyer, "mm:airtel_ug", "k-mm-on-hosted")
    assert hosted.status_code == 200, hosted.text
    hosted_dep = deposit_of(db, hosted)
    assert hosted.json()["checkout_url"] == f"https://soncopay.com/pay/{hosted_dep.external_payment_id}"
    fake.set(hosted_dep.external_payment_id, status="paid", asset="UGX", network=None)
    data = {"id": hosted_dep.external_payment_id, "order_id": hosted_dep.order_id}
    assert post_webhook(client, "payment.paid", data, delivery="dlv_on_hosted").status_code == 200
    db.expire_all()
    assert db.get(Deposit, hosted_dep.id).status == DepositStatus.VALIDATED
    assert len(fake.chosen) == 1                                    # nothing more reached a phone


def test_switched_off_after_creation_the_phone_step_stops_and_the_payment_is_still_confirmed(
        client, ledger, fake, buyer, monkeypatch):
    db = ledger
    switch(monkeypatch, "on")
    configure(db)
    fake.mobile_money = [MTN_BJ]
    created = buy_with(client, buyer, "mm:mtn_bj", "k-mm-live")
    assert created.status_code == 200, created.text
    dep = deposit_of(db, created)
    switch(monkeypatch, "off")
    refused_phone_step(client, buyer, dep, fake)
    row, shown = status_after(client, db, fake, buyer, dep, status="waiting")
    assert row.status == DepositStatus.PENDING and set(shown) == PRODUCTION_STATUS_KEYS
    fake.set(dep.external_payment_id, status="paid", asset="XOF", network=None)
    data = {"id": dep.external_payment_id, "order_id": dep.order_id}
    assert post_webhook(client, "payment.paid", data, delivery="dlv_switch_1").status_code == 200
    db.expire_all()
    assert db.get(Deposit, dep.id).status == DepositStatus.VALIDATED
    assert len(db.query(AffiliateCommission).filter(AffiliateCommission.deposit_id == dep.id).all()) == 1
