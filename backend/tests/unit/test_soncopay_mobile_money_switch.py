"""SONCOPAY_MOBILE_MONEY_ENABLED: the switch of SoncoPay mobile money (phone approval, 1f62511c).

OFF unless the server sets the literal "true" (the same pattern as INTERNAL_WALLET_PAYMENTS_ENABLED):
  * OFF / unset: no mobile money method is listed, a new mobile money payment is refused with
    MOBILE_MONEY_DISABLED before anything is written or sent to SoncoPay, and no request reaches a phone;
  * USDT (BEP20, TRC20) and card payments are created exactly as before;
  * a mobile money payment created while it was ON is still confirmed by the webhook and the status checks,
    so a payment is never left behind;
  * ON: the methods are listed and the phone flow works (the whole flow: test_soncopay_mobile_money.py).

SoncoPay is a fake (httpx.MockTransport); every key, number and account is SYNTHETIC.
"""
from __future__ import annotations

import asyncio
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
    buy,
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


@pytest.fixture
def fake(monkeypatch):
    f = FakeMobileSonco()
    monkeypatch.setattr(soncopay_client, "_transport", lambda: httpx.MockTransport(f.handler))
    monkeypatch.setattr(soncopay_client, "_backoff", lambda *_a: 0)
    smm._locks.clear()
    from app.core import rate_limit

    rate_limit._buckets.clear()
    return f


def switch(monkeypatch, on: bool):
    monkeypatch.setattr(settings, FLAG, on)
    scp._methods_cache.update(checked=0.0)


def created_at_soncopay(fake) -> int:
    return len([c for c in fake.calls if c[0] == "POST" and c[1] == "/v1/payments"])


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
# 2. OFF (and unset): nothing listed, nothing created, nothing sent to a phone; USDT and card unchanged
# ===========================================================================

@pytest.mark.parametrize("state", ["off", "unset"])
def test_off_lists_no_mobile_money_and_refuses_a_new_one_before_anything_is_written(
        client, ledger, fake, buyer, monkeypatch, state):
    db = ledger
    if state == "off":
        switch(monkeypatch, False)
    elif FLAG in os.environ:
        pytest.skip(f"{FLAG} is set in this environment")
    configure(db)
    card_row(db)
    fake.card = True
    fake.mobile_money = [MTN_BJ, ORANGE_CI]                         # SoncoPay itself offers them
    shown = client.get(GATEWAY, headers=bearer(buyer)).json()
    assert [(m["code"], m["kind"]) for m in shown["methods"]] == [("usdt_bsc", "crypto"), ("card", "card")]
    refused = buy_with(client, buyer, "mm:mtn_bj", "k-mm-off")
    assert refused.status_code == 409 and code_of(refused) == "MOBILE_MONEY_DISABLED"
    assert "not available" in refused.json()["detail"]["message"]
    assert db.query(Deposit).count() == 0 and created_at_soncopay(fake) == 0
    # USDT on BSC and the card: created as before, with no mobile money field in their answers.
    for method, key in (("usdt_bsc", "k-usdt"), ("card", "k-card")):
        created = buy_with(client, buyer, method, key)
        assert created.status_code == 200, created.text
        dep = deposit_of(db, created)
        _row, payload = status_after(client, db, fake, buyer, dep, status="waiting")
        assert "mobile_money_flow" not in payload and payload["payment_method"] == method
    assert created_at_soncopay(fake) == 2


def test_off_keeps_usdt_on_tron_as_before(client, ledger, fake, buyer, monkeypatch):
    db = ledger
    switch(monkeypatch, False)
    configure(db)
    fake.trc20 = True
    fake.mobile_money = [MTN_BJ]
    codes = [m["code"] for m in client.get(GATEWAY, headers=bearer(buyer)).json()["methods"]]
    assert codes == ["usdt_bsc", "usdt_trc20"]
    created = buy_with(client, buyer, "usdt_trc20", "k-trc")
    assert created.status_code == 200, created.text
    dep = deposit_of(db, created)
    sent = fake.payments[dep.external_payment_id]["_body"]
    assert dep.crypto_currency == "usdt_trc20" and sent["methods"] == ["USDT:TRON"]


def test_a_payment_refused_by_soncopay_is_not_retried_as_mobile_money_once_switched_off(
        client, ledger, fake, buyer, monkeypatch):
    db = ledger
    switch(monkeypatch, True)
    configure(db)
    fake.mobile_money = [MTN_BJ]
    fake.fail_create = 422
    assert buy_with(client, buyer, "mm:mtn_bj", "k-mm-retry").status_code == 502
    dep = db.query(Deposit).one()
    assert dep.status == DepositStatus.FAILED and dep.external_payment_id is None
    fake.fail_create = None
    switch(monkeypatch, False)
    posts = created_at_soncopay(fake)
    again = buy_with(client, buyer, "mm:mtn_bj", "k-mm-retry")      # the same order, retried
    assert again.status_code == 409 and code_of(again) == "MOBILE_MONEY_DISABLED"
    with pytest.raises(scp.MobileMoneyDisabled):                    # the last guard, right before SoncoPay
        asyncio.run(scp.create_checkout(db, dep.id, description="synthetic"))
    assert created_at_soncopay(fake) == posts and len(fake.payments) == 0


# ===========================================================================
# 3. A payment created while ON: no phone request once OFF, but webhook and status checks still confirm it
# ===========================================================================

def test_switched_off_after_creation_sends_nothing_to_the_phone_but_the_payment_is_still_confirmed(
        client, ledger, fake, buyer, monkeypatch):
    db = ledger
    switch(monkeypatch, True)
    configure(db)
    fake.mobile_money = [MTN_BJ]
    created = buy_with(client, buyer, "mm:mtn_bj", "k-mm-live")
    assert created.status_code == 200, created.text
    dep = deposit_of(db, created)
    switch(monkeypatch, False)

    quote = client.get(QUOTE.format(dep.id), headers=bearer(buyer))
    assert quote.status_code == 409 and code_of(quote) == "MOBILE_MONEY_DISABLED"
    sent = client.post(URL.format(dep.id), headers=bearer(buyer),
                       json={"phone": "+229 90 00 00 01", "confirmed_total": "6100", "confirmed_currency": "XOF"})
    assert sent.status_code == 409 and code_of(sent) == "MOBILE_MONEY_DISABLED"
    assert fake.chosen == [] and not any(c[1].endswith(("/methods", "/method")) and c[1].startswith("/v1/payments/")
                                         for c in fake.calls)

    # Status checks still read SoncoPay; the page is told to use SoncoPay's own page (no phone step).
    row, shown = status_after(client, db, fake, buyer, dep, status="waiting")
    assert row.status == DepositStatus.PENDING and shown["mobile_money_flow"] is False
    assert shown["checkout_url"] == created.json()["checkout_url"]

    # The webhook confirms it, once.
    fake.set(dep.external_payment_id, status="paid", asset="XOF", network=None)
    data = {"id": dep.external_payment_id, "order_id": dep.order_id}
    assert post_webhook(client, "payment.paid", data, delivery="dlv_switch_1").status_code == 200
    assert post_webhook(client, "payment.paid", data, delivery="dlv_switch_1").json().get("duplicate") is True
    db.expire_all()
    assert db.get(Deposit, dep.id).status == DepositStatus.VALIDATED
    assert len(db.query(AffiliateCommission).filter(AffiliateCommission.deposit_id == dep.id).all()) == 1
    # A replay of the same order is answered with the payment already made, never refused.
    replay = buy_with(client, buyer, "mm:mtn_bj", "k-mm-live")
    assert replay.status_code == 200 and replay.json()["deposit_id"] == dep.id


def test_the_status_check_confirms_a_mobile_money_payment_while_switched_off(client, ledger, fake, buyer,
                                                                             monkeypatch):
    db = ledger
    switch(monkeypatch, True)
    configure(db)
    fake.mobile_money = [MTN_BJ]
    dep = deposit_of(db, buy_with(client, buyer, "mm:mtn_bj", "k-mm-status"))
    switch(monkeypatch, False)
    row, shown = status_after(client, db, fake, buyer, dep, status="paid", asset="XOF", network=None)
    assert row.status == DepositStatus.VALIDATED and shown["is_confirmed"] is True


# ===========================================================================
# 4. ON: listed, created, quoted and sent to the phone
# ===========================================================================

def test_on_offers_mobile_money_and_runs_the_phone_flow(client, ledger, fake, buyer, monkeypatch):
    db = ledger
    switch(monkeypatch, True)
    configure(db)
    fake.mobile_money = [AIRTEL_UG]
    shown = client.get(GATEWAY, headers=bearer(buyer)).json()
    assert "mm:airtel_ug" in [m["code"] for m in shown["methods"]]
    created = client.post("/api/v1/payments/create", headers={**bearer(buyer), "Idempotency-Key": "k-mm-on"},
                          json={"amount": 50.0, "currency": "usd", "product_code": "annual_membership",
                                "payment_method": "mm:airtel_ug"})
    assert created.status_code == 200, created.text
    dep = deposit_of(db, created)
    _row, status = status_after(client, db, fake, buyer, dep, status="new")
    assert status["mobile_money_flow"] is True
    assert client.get(QUOTE.format(dep.id), headers=bearer(buyer)).status_code == 200
    sent = ask(client, buyer, dep)
    assert sent.status_code == 200, sent.text
    assert len(fake.chosen) == 1 and fake.chosen[0]["phone"] == "+256700000123"
