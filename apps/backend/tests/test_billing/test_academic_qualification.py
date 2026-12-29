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


async def _academic(user_id: str, at: int) -> None:
    await _upsert(
        user_id,
        status_=SubscriptionStatus.ACTIVE,
        tier=PlanTier.ACADEMIC,
        event_at=_at(at),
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


async def test_a_tenant_without_a_users_row_is_stamped_without_a_domain(setup_database):
    await _academic("dev-user-default", 0)

    row = await _row("dev-user-default")
    assert row["academic_qualified_at"] is not None
    assert row["academic_domain"] is None
    await Subscription.get_motor_collection().delete_many(
        {"user_id": "dev-user-default"}
    )
