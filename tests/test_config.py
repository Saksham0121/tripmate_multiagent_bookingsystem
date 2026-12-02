import pytest

from tripmate.shared.config import Settings, UnsafeConfigError, assert_safe_mode


def make(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_demo_mode_rejects_live_payment_key():
    with pytest.raises(UnsafeConfigError):
        assert_safe_mode(make(tripmate_mode="demo", razorpay_key_id="rzp_live_abc"))


def test_demo_mode_rejects_live_duffel_key():
    with pytest.raises(UnsafeConfigError):
        assert_safe_mode(make(tripmate_mode="demo", duffel_access_token="duffel_live_abc"))


def test_demo_mode_accepts_test_keys():
    assert_safe_mode(make(tripmate_mode="demo", razorpay_key_id="rzp_test_abc"))


def test_live_mode_rejects_test_keys():
    with pytest.raises(UnsafeConfigError):
        assert_safe_mode(make(tripmate_mode="live", razorpay_key_id="rzp_test_abc"))


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        make(tripmate_mode="prod")


async def test_schema_bootstrap_is_safe_when_services_start_together():
    import asyncio

    from tests.conftest import DB_UP
    from tripmate.shared.db import open_pool
    if not DB_UP:
        import pytest
        pytest.skip("Postgres not running (make up)")
    pools = await asyncio.gather(*(open_pool() for _ in range(7)))  # the 7 agent containers at once
    for p in pools:
        await p.close()


def test_tests_never_enable_langfuse():
    from tripmate.shared.config import get_settings
    from tripmate.shared.tracing import init_tracing
    assert get_settings().langfuse_public_key == "" and init_tracing() == []
