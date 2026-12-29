"""Closing an account (#1298): billing stops, the data goes, the sign-in records go.

Real Mongo documents throughout, a real minted API token, and the NextAuth rows the
adapter writes (`users` by `_id`, `accounts` and `sessions` by `userId`, both
ObjectIds). Stripe is stood in for at `stripe_client`, the seam the webhook tests use.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from asgi_lifespan import LifespanManager
from bson import ObjectId
from httpx import ASGITransport, AsyncClient

from app.billing import stripe_client
from app.main import app
from app.models.notification_preference import NotificationPreference
from app.models.product_event import ProductEvent
from app.models.subscription import PlanTier, Subscription, SubscriptionStatus
from app.models.usage import UsageRecord
from app.schemas.erasure import DeletionManifest
from tests.api_tokens import mint_api_token

_SECRET = "test-secret"
CLOSE = "/api/v1/users/me/close"


@pytest.fixture
def person():
    return ObjectId()


@pytest.fixture(autouse=True)
async def _nextauth_rows_are_cleared(setup_database):
    """The NextAuth collections are not Beanie models, so `setup_database` does not
    clear them; other suites count `users` (the probe's signup rate)."""
    database = Subscription.get_motor_collection().database
    address, name = database.client.address, database.name
    yield
    # The app's shutdown has closed the client the test used, so clear with our own.
    from pymongo import MongoClient

    with MongoClient(*address) as own:
        for collection in ("users", "accounts", "sessions"):
            own[name][collection].delete_many({})


@pytest.fixture
async def client(setup_database, person):
    token = mint_api_token(str(person), "someone@example.com", secret=_SECRET)
    with patch("app.auth.nextauth_auth.NEXTAUTH_SECRET", _SECRET), \
         patch("app.auth.nextauth_auth.SKIP_AUTH", False):
        async with LifespanManager(app):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://t",
                headers={"Authorization": f"Bearer {token}"},
            ) as c:
                yield c


@pytest.fixture
def cancels(monkeypatch):
    asked: list[str] = []

    async def cancel(subscription_id):
        asked.append(subscription_id)

    monkeypatch.setattr(stripe_client, "cancel_subscription", cancel)
    return asked


def _database():
    return Subscription.get_motor_collection().database


async def _an_account(person: ObjectId, *, paid: bool) -> None:
    """What a signed-up account holds: the NextAuth rows and some account state."""
    db = _database()
    await db["users"].insert_one({"_id": person, "email": "someone@example.com"})
    await db["accounts"].insert_one({"userId": person, "provider": "google", "providerAccountId": "g-1"})
    await db["sessions"].insert_one({"userId": person, "sessionToken": "s-1"})
    uid = str(person)
    await UsageRecord(user_id=uid, period_key="2026-12", metric="uploads", units=3).insert()
    await NotificationPreference(user_id=uid, job_emails=False).insert()
    await ProductEvent(user_id=uid, event="account_created").insert()
    if paid:
        await Subscription(
            user_id=uid,
            plan_tier=PlanTier.PRO,
            status=SubscriptionStatus.ACTIVE,
            stripe_customer_id="cus_close_1",
            stripe_subscription_id="sub_close_1",
            current_period_end=datetime.now(UTC) + timedelta(days=20),
        ).insert()


async def _left(person: ObjectId) -> dict[str, int]:
    db, uid = _database(), str(person)
    return {
        "users": await db["users"].count_documents({"_id": person}),
        "accounts": await db["accounts"].count_documents({"userId": person}),
        "sessions": await db["sessions"].count_documents({"userId": person}),
        "usage": await UsageRecord.find(UsageRecord.user_id == uid).count(),
        "prefs": await NotificationPreference.find(NotificationPreference.user_id == uid).count(),
        "events": await ProductEvent.find(ProductEvent.user_id == uid).count(),
    }


_GONE = {"users": 0, "accounts": 0, "sessions": 0, "usage": 0, "prefs": 0, "events": 0}


async def test_a_free_account_is_closed_whole(client, person, cancels):
    await _an_account(person, paid=False)

    response = await client.post(CLOSE)

    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert await _left(person) == _GONE
    assert cancels == []


async def test_a_paid_account_stops_billing_and_keeps_only_the_billing_record(client, person, cancels):
    await _an_account(person, paid=True)

    response = await client.post(CLOSE)

    assert response.status_code == 200
    assert cancels == ["sub_close_1"]
    assert await _left(person) == _GONE
    sub = await Subscription.find_one(Subscription.user_id == str(person))
    assert sub is not None and sub.status == SubscriptionStatus.CANCELED
    assert sub.effective_tier == PlanTier.FREE
    assert "cancelled the Stripe subscription" in response.json()["manifest"]["notes"]


async def test_another_persons_sign_in_records_are_untouched(client, person, cancels):
    await _an_account(person, paid=False)
    other = ObjectId()
    await _database()["users"].insert_one({"_id": other, "email": "other@example.com"})
    await _database()["accounts"].insert_one({"userId": other, "provider": "github"})

    await client.post(CLOSE)

    assert await _database()["users"].count_documents({"_id": other}) == 1
    assert await _database()["accounts"].count_documents({"userId": other}) == 1


async def test_when_stripe_will_not_cancel_nothing_changes(client, person, monkeypatch):
    await _an_account(person, paid=True)

    async def refuse(subscription_id):
        raise stripe_client.BillingProviderError("down")

    monkeypatch.setattr(stripe_client, "cancel_subscription", refuse)

    response = await client.post(CLOSE)

    assert response.status_code == 503  # the body is sanitised (#269); the page words it
    left = await _left(person)
    assert left["users"] == 1 and left["usage"] == 1 and left["events"] == 1
    sub = await Subscription.find_one(Subscription.user_id == str(person))
    assert sub is not None and sub.status == SubscriptionStatus.ACTIVE


async def test_an_erasure_with_residuals_keeps_the_account_for_a_retry(client, person, cancels, monkeypatch):
    await _an_account(person, paid=False)
    from app.services.erasure_service import dataset_erasure_service

    async def residual(user_id, **_):
        return DeletionManifest(
            target_type="user", target_id=user_id, subject_user_id=user_id,
            failures=["s3 delete: timed out"],
        )

    monkeypatch.setattr(dataset_erasure_service, "erase_user", residual)

    response = await client.post(CLOSE)

    assert response.status_code == 200
    assert response.json()["status"] == "completed_with_residuals"
    left = await _left(person)
    assert left["users"] == 1 and left["accounts"] == 1 and left["usage"] == 1


async def test_closing_twice_is_harmless(client, person, cancels):
    await _an_account(person, paid=True)

    await client.post(CLOSE)
    again = await client.post(CLOSE)

    assert again.status_code == 200
    assert cancels == ["sub_close_1"]  # an already-cancelled subscription is not asked again


async def test_closing_needs_a_signed_in_caller(setup_database):
    with patch("app.auth.nextauth_auth.SKIP_AUTH", False):
        async with LifespanManager(app):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
                response = await c.post(CLOSE)

    assert response.status_code in (401, 403)


async def test_an_identity_that_is_not_an_object_id_has_no_sign_in_records(setup_database, cancels):
    from app.services.account_closure import close_account

    manifest, cancelled = await close_account("dev-user-default")

    assert not cancelled
    assert any("not an ObjectId" in note for note in manifest.notes)
