"""When and how a tenant qualified for Academic is stamped by the webhook.

The 12-month re-check counts from `academic_qualified_at` and treats a Google
Workspace account (`academic_workspace`) as the stronger kind, so the stamp must be
written once when the tier becomes ACADEMIC, never moved by later events, and
cleared when the tenant leaves Academic. Real documents, real webhook upsert.
"""

from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId

from app.api.routes.billing_webhook import _upsert
from app.billing import academic
from app.billing.academic import (
    forget_academic_qualification,
    record_academic_qualification,
)
from app.models.subscription import PlanTier, Subscription, SubscriptionStatus

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def tenant(setup_database):
    """A NextAuth `users` row with a verified university address; yields its id."""
    user_id = ObjectId()
    users = Subscription.get_motor_collection().database["users"]
    await users.insert_one(
        {
            "_id": user_id,
            "email": "ada@ox.ac.uk",
            "verified_email": "ada@ox.ac.uk",
            "verified_email_workspace": "ox.ac.uk",
        }
    )
    yield str(user_id)
    await users.delete_one({"_id": user_id})
    await Subscription.get_motor_collection().delete_many({"user_id": str(user_id)})


async def _row(user_id: str) -> dict:
    return await Subscription.get_motor_collection().find_one({"user_id": user_id})


def _at(seconds: int) -> datetime:
    return datetime(2027, 1, 10, tzinfo=UTC) + timedelta(seconds=seconds)


async def _academic(user_id: str, at: int, subscription: str = "sub_1") -> None:
    await _upsert(
        user_id,
        status_=SubscriptionStatus.ACTIVE,
        tier=PlanTier.ACADEMIC,
        subscription_id=subscription,
        event_at=_at(at),
    )


async def _raw(user_id: str, **fields) -> None:
    """Change the row as the reconciliation does: a raw write, no webhook hook."""
    await Subscription.get_motor_collection().update_one(
        {"user_id": user_id}, {"$set": fields}
    )


async def test_becoming_academic_stamps_the_domain_and_workspace(tenant):
    await _academic(tenant, 0)

    row = await _row(tenant)
    assert row["academic_qualified_at"] is not None
    assert row["academic_domain"] == "ox.ac.uk"
    assert row["academic_workspace"] == "ox.ac.uk"


async def test_a_personal_google_account_is_stamped_without_a_workspace(tenant):
    users = Subscription.get_motor_collection().database["users"]
    await users.update_one(
        {"_id": ObjectId(tenant)}, {"$set": {"verified_email_workspace": None}}
    )

    await _academic(tenant, 0)

    row = await _row(tenant)
    assert row["academic_domain"] == "ox.ac.uk"
    assert row["academic_workspace"] is None


async def test_a_later_event_never_moves_the_clock(tenant):
    await _academic(tenant, 0)
    first = (await _row(tenant))["academic_qualified_at"]

    await _academic(tenant, 60)
    await _upsert(tenant, status_=SubscriptionStatus.PAST_DUE, event_at=_at(120))

    assert (await _row(tenant))["academic_qualified_at"] == first


async def test_moving_to_another_tier_clears_the_stamp(tenant):
    await _academic(tenant, 0)

    await _upsert(
        tenant, status_=SubscriptionStatus.ACTIVE, tier=PlanTier.PRO, event_at=_at(60)
    )

    row = await _row(tenant)
    assert "academic_qualified_at" not in row
    assert "academic_domain" not in row
    assert "academic_workspace" not in row


async def test_cancelling_clears_the_stamp_so_a_new_purchase_qualifies_afresh(tenant):
    await _academic(tenant, 0)
    first = (await _row(tenant))["academic_qualified_at"]

    await _upsert(tenant, status_=SubscriptionStatus.CANCELED, event_at=_at(60))
    assert "academic_qualified_at" not in await _row(tenant)

    await _academic(tenant, 120)
    assert (await _row(tenant))["academic_qualified_at"] > first


async def test_a_stale_event_changes_nothing(tenant):
    await _academic(tenant, 60)
    first = (await _row(tenant))["academic_qualified_at"]

    await _upsert(
        tenant, status_=SubscriptionStatus.ACTIVE, tier=PlanTier.PRO, event_at=_at(0)
    )

    assert (await _row(tenant))["academic_qualified_at"] == first


@pytest.fixture
async def dev_tenant(setup_database):
    yield "dev-user-default"
    await Subscription.get_motor_collection().delete_many(
        {"user_id": "dev-user-default"}
    )


async def test_a_tenant_without_a_users_row_is_stamped_without_a_domain(dev_tenant):
    await _academic(dev_tenant, 0)

    row = await _row(dev_tenant)
    assert row["academic_qualified_at"] is not None
    assert row["academic_domain"] is None


async def test_the_stamp_names_the_subscription_it_was_made_for(tenant):
    await _academic(tenant, 0, subscription="sub_first")

    assert (await _row(tenant))["academic_subscription_id"] == "sub_first"


async def test_a_new_subscription_qualifies_afresh_after_a_reconciled_cancellation(
    tenant,
):
    """The reconciliation cancels with a raw write, so nothing clears the stamp."""
    await _academic(tenant, 0, subscription="sub_first")
    first = (await _row(tenant))["academic_qualified_at"]
    await _raw(tenant, status=SubscriptionStatus.CANCELED.value)

    await _academic(tenant, 60, subscription="sub_second")

    row = await _row(tenant)
    assert row["academic_subscription_id"] == "sub_second"
    assert row["academic_qualified_at"] > first


async def test_a_late_hook_never_stamps_a_row_already_moved_off_academic(tenant):
    """Two events in flight: the newer moved the row to Pro before the older's hook ran."""
    await _upsert(
        tenant,
        status_=SubscriptionStatus.ACTIVE,
        tier=PlanTier.PRO,
        subscription_id="sub_1",
        event_at=_at(60),
    )

    await record_academic_qualification(tenant)

    assert "academic_qualified_at" not in await _row(tenant)


async def test_a_late_clear_never_removes_the_stamp_of_a_row_on_academic(tenant):
    await _academic(tenant, 0)

    await forget_academic_qualification(tenant)

    assert (await _row(tenant))["academic_qualified_at"] is not None


async def test_an_event_with_no_tier_never_stamps_an_unstamped_row(tenant):
    await _upsert(
        tenant,
        status_=SubscriptionStatus.PAST_DUE,
        subscription_id="sub_1",
        event_at=_at(0),
    )

    assert "academic_qualified_at" not in await _row(tenant)


async def _no_account(user_id: str) -> dict:
    return {}


@pytest.mark.parametrize(
    "helper", [record_academic_qualification, forget_academic_qualification]
)
async def test_a_failed_write_is_an_error_and_never_raises(
    tenant, helper, monkeypatch, caplog
):
    class _Broken:
        async def update_one(self, *args, **kwargs):
            raise RuntimeError("database down")

    monkeypatch.setattr(
        academic.Subscription,
        "get_motor_collection",
        classmethod(lambda cls: _Broken()),
    )
    monkeypatch.setattr(academic, "_verified_account", _no_account)

    await helper(tenant)

    assert [r for r in caplog.records if r.levelname == "ERROR"]
