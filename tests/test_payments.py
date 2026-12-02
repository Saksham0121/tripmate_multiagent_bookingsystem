import json
import uuid

import pytest

from tripmate.agents.booking_agent import payments
from tripmate.agents.booking_agent import sandbox_pay as gw
from tripmate.shared.config import Settings, UnsafeConfigError, assert_safe_mode
from tripmate.shared.schemas import Money

pytestmark = pytest.mark.db
AMOUNT = Money.from_rupees(7267)


def key() -> str:
    return uuid.uuid4().hex * 2  # 64 chars, like a sha256 booking key


# --- simulated gateway ---

async def test_gateway_order_idempotent_by_receipt(pool):
    r = f"r-{uuid.uuid4().hex[:20]}"
    a, b = await gw.create_order(pool, AMOUNT, r), await gw.create_order(pool, AMOUNT, r)
    assert a["id"] == b["id"] and a["id"].startswith("order_") and a["amount"] == 726700


async def test_gateway_checkout_success_is_signed_and_captured(pool):
    order = await gw.create_order(pool, AMOUNT, f"r-{uuid.uuid4().hex[:20]}")
    res = await gw.checkout(pool, order["id"], "upi", "success")
    assert res["order_id"] == order["id"] and res["payment_id"].startswith("pay_")
    assert payments.verify_payment_signature(res["order_id"], res["payment_id"], res["signature"])
    p = await gw.fetch_payment(pool, res["payment_id"])
    assert p["status"] == "captured" and p["amount"] == 726700 and p["order_id"] == order["id"]


async def test_gateway_double_pay_returns_same_payment(pool):
    order = await gw.create_order(pool, AMOUNT, f"r-{uuid.uuid4().hex[:20]}")
    a = await gw.checkout(pool, order["id"], "card", "success")
    b = await gw.checkout(pool, order["id"], "card", "success")
    assert a["payment_id"] == b["payment_id"]


async def test_gateway_failure(pool):
    order = await gw.create_order(pool, AMOUNT, f"r-{uuid.uuid4().hex[:20]}")
    res = await gw.checkout(pool, order["id"], "card", "failure")
    assert "signature" not in res and res["error"]["reason"] == "payment_failed"
    assert (await gw.fetch_payment(pool, res["payment_id"]))["status"] == "failed"


async def test_gateway_refund_idempotent_and_capped(pool):
    order = await gw.create_order(pool, AMOUNT, f"r-{uuid.uuid4().hex[:20]}")
    pid = (await gw.checkout(pool, order["id"], "upi", "success"))["payment_id"]
    k = f"rf-{uuid.uuid4()}"
    a = await gw.refund(pool, pid, Money.from_rupees(1050), k)
    b = await gw.refund(pool, pid, Money.from_rupees(1050), k)
    assert a["id"] == b["id"]
    assert (await gw.fetch_payment(pool, pid))["amount_refunded"] == 105000
    with pytest.raises(gw.GatewayError):
        await gw.refund(pool, pid, AMOUNT, f"rf-{uuid.uuid4()}")  # more than what's left


# --- TripMate (merchant) side ---

async def paid(pool, amount=AMOUNT, outcome="success"):
    bk = key()
    order = await payments.create_order(pool, amount, bk, "u1")
    return bk, order, await gw.checkout(pool, order["order_id"], "upi", outcome)


async def test_create_order_reuses_order_for_same_booking_key(pool):
    bk = key()
    a = await payments.create_order(pool, AMOUNT, bk, "u1")
    b = await payments.create_order(pool, AMOUNT, bk, "u1")
    assert a["order_id"] == b["order_id"]


async def test_confirm_good_payment(pool):
    bk, order, res = await paid(pool)
    pid = await payments.confirm_payment(pool, order["order_id"], AMOUNT, res)
    assert pid == res["payment_id"]
    assert (await payments.payment_for(pool, bk))["status"] == "CAPTURED"


@pytest.mark.parametrize("tamper", ["signature", "order_id", "amount", "failed"])
async def test_confirm_rejects_bad_payment(pool, tamper):
    bk, order, res = await paid(pool, outcome="failure" if tamper == "failed" else "success")
    expected = AMOUNT
    if tamper == "signature":
        res = {**res, "signature": "0" * 64}
    if tamper == "order_id":
        other = await payments.create_order(pool, AMOUNT, key(), "u1")
        res = {**res, "order_id": other["order_id"]}
    if tamper == "amount":
        expected = Money.from_rupees(9999)
    with pytest.raises(payments.PaymentError):
        await payments.confirm_payment(pool, order["order_id"], expected, res)
    assert (await payments.payment_for(pool, bk))["status"] != "CAPTURED"


async def test_merchant_refund_idempotent(pool):
    bk, order, res = await paid(pool)
    await payments.confirm_payment(pool, order["order_id"], AMOUNT, res)
    a = await payments.refund(pool, bk, Money.from_rupees(1050), f"{bk}:refund:stay1")
    b = await payments.refund(pool, bk, Money.from_rupees(1050), f"{bk}:refund:stay1")
    assert a == b
    assert (await payments.payment_for(pool, bk))["refunded_minor"] == 105000


async def test_webhook_signature_and_dedupe(pool):
    _, order, res = await paid(pool)
    body, sig, event_id = gw.build_webhook("payment.captured", {"payment_id": res["payment_id"],
                                                                "order_id": order["order_id"]})
    assert await payments.handle_webhook(pool, body, sig, event_id) == "processed"
    assert await payments.handle_webhook(pool, body, sig, event_id) == "duplicate"
    with pytest.raises(payments.InvalidSignature):
        await payments.handle_webhook(pool, body + b" ", sig, f"evt_{uuid.uuid4().hex}")
    assert json.loads(body)["event"] == "payment.captured"


def test_live_mode_refuses_sandbox_gateway():
    with pytest.raises(UnsafeConfigError):
        assert_safe_mode(Settings(_env_file=None, tripmate_mode="live", payment_provider="sandbox"))
