"""The counts production's reconciliation prints before and after `--apply`."""

import pytest

from app.billing import subscription_counts
from app.models.subscription import PlanTier, Subscription, SubscriptionStatus


async def _seed(user_id: str, tier: PlanTier, status: SubscriptionStatus) -> None:
    await Subscription(user_id=user_id, plan_tier=tier, status=status).insert()


async def test_it_counts_the_stored_rows_by_tier_and_status(setup_database, capsys):
    await _seed("u-1", PlanTier.PRO, SubscriptionStatus.ACTIVE)
    await _seed("u-2", PlanTier.PRO, SubscriptionStatus.ACTIVE)
    await _seed("u-3", PlanTier.PRO, SubscriptionStatus.PAST_DUE)
    await _seed("u-4", PlanTier.FREE, SubscriptionStatus.CANCELED)

    assert await subscription_counts.main(["before"]) == 0

    assert capsys.readouterr().out == (
        "subscriptions by tier and status (before):\n"
        "  free/canceled: 1\n"
        "  pro/active: 2\n"
        "  pro/past_due: 1\n"
        "  total: 4\n"
    )


async def test_an_empty_table_still_prints_its_total(setup_database, capsys):
    assert await subscription_counts.main(["after"]) == 0

    assert (
        capsys.readouterr().out
        == "subscriptions by tier and status (after):\n  total: 0\n"
    )


@pytest.mark.parametrize("argv", [[], ["during"], ["before", "after"]])
async def test_only_before_or_after_is_accepted(argv, capsys):
    assert await subscription_counts.main(argv) == 2
    assert "usage:" in capsys.readouterr().out


async def test_a_missing_setting_is_named(monkeypatch, capsys):
    monkeypatch.delenv("MONGODB_DB", raising=False)

    assert await subscription_counts.main(["before"]) == 2
    assert capsys.readouterr().out == "missing settings: MONGODB_DB\n"


async def test_an_unreachable_database_is_reported_by_class_only(monkeypatch, capsys):
    monkeypatch.setenv(
        "MONGODB_URI", "mongodb://127.0.0.1:1/?serverSelectionTimeoutMS=200"
    )

    assert await subscription_counts.main(["before"]) == 3
    out = capsys.readouterr().out
    assert (
        out
        == "could not count the subscriptions (before): ServerSelectionTimeoutError\n"
    )
