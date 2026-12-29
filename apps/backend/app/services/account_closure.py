"""Close an account: stop billing, erase the data, delete the sign-in records (#1298).

`erase_user` ("erase my data, keep my account") deliberately keeps the account and its
billing. Closing goes further, in an order chosen so that a failure part-way never
leaves a customer billed for an account they can no longer reach:

1. **Cancel the Stripe subscription now.** If Stripe will not cancel it, nothing else
   happens (`ClosureBlocked`): the account stays whole and the request can be retried.
2. **Erase the data** (`erase_user`). A manifest with failures stops here, before the
   sign-in records go, so the customer can still sign in and retry.
3. **Delete what only an open account needs:** usage counters and the notification
   setting.
4. **Delete the NextAuth `users`, `accounts` and `sessions` rows.** A later sign-in with
   the same Google or GitHub identity creates a new user, with a new id, so it starts
   on FREE with no data and no quota used.

The `Subscription` row is kept, cancelled. It is the billing record that goes with
the Stripe customer and invoices, which stay in Stripe as the law requires, and the
Privacy Policy says so. Keeping it also means the `customer.subscription.deleted`
that the cancellation sends has a row to land on instead of creating one.

Sessions are JWTs, so deleting the rows does not end a session on another device by
itself: the frontend's `jwt` callback re-checks that the user still exists
(`lib/account-exists.ts`) and ends the session when it does not.
"""

import logging

from bson import ObjectId

from app.billing import stripe_client
from app.models.notification_preference import NotificationPreference
from app.models.subscription import Subscription, SubscriptionStatus
from app.models.usage import UsageRecord
from app.schemas.erasure import DeletionManifest
from app.services.erasure_service import dataset_erasure_service

logger = logging.getLogger(__name__)

#: The NextAuth MongoDB adapter's collections that hold the person, keyed by the
#: user's ObjectId (`_id` on `users`, `userId` on the other two).
_NEXTAUTH_COLLECTIONS = (("users", "_id"), ("accounts", "userId"), ("sessions", "userId"))


class ClosureBlocked(Exception):
    """The subscription could not be cancelled; nothing was changed."""


async def _cancel_billing(user_id: str) -> bool:
    """Cancel the live subscription in Stripe. Returns whether one was cancelled."""
    sub = await Subscription.find_one(Subscription.user_id == user_id)
    if sub is None or not sub.stripe_subscription_id or sub.status == SubscriptionStatus.CANCELED:
        return False
    try:
        await stripe_client.cancel_subscription(sub.stripe_subscription_id)
    except (stripe_client.BillingNotConfigured, stripe_client.BillingProviderError) as exc:
        raise ClosureBlocked(type(exc).__name__) from exc
    await Subscription.get_motor_collection().update_one(
        {"user_id": user_id}, {"$set": {"status": SubscriptionStatus.CANCELED.value}}
    )
    return True


async def _delete_open_account_state(user_id: str, manifest: DeletionManifest) -> None:
    usage = await UsageRecord.find(UsageRecord.user_id == user_id).delete()
    prefs = await NotificationPreference.find(NotificationPreference.user_id == user_id).delete()
    manifest.documents_deleted["usage_records"] = getattr(usage, "deleted_count", 0) or 0
    manifest.documents_deleted["notification_preferences"] = getattr(prefs, "deleted_count", 0) or 0


async def _delete_sign_in_records(user_id: str, manifest: DeletionManifest) -> None:
    """Delete the person's NextAuth rows. The development and test identities are not
    ObjectIds and have none."""
    if not ObjectId.is_valid(user_id):
        manifest.notes.append("no sign-in records: the account id is not an ObjectId")
        return
    database = Subscription.get_motor_collection().database
    oid = ObjectId(user_id)
    for collection, key in _NEXTAUTH_COLLECTIONS:
        result = await database[collection].delete_many({key: oid})
        manifest.documents_deleted[f"nextauth_{collection}"] = result.deleted_count


async def close_account(user_id: str, *, reason: str | None = None) -> tuple[DeletionManifest, bool]:
    """Close the account. Returns the manifest and whether a subscription was cancelled.

    Raises `ClosureBlocked` when Stripe will not cancel the subscription. A manifest
    with failures means the erasure left residuals and the sign-in records were kept,
    so the caller can retry; every step is idempotent.
    """
    cancelled = await _cancel_billing(user_id)
    manifest = await dataset_erasure_service.erase_user(
        user_id, actor_id=user_id, reason=reason or "account closure"
    )
    if cancelled:
        manifest.notes.append("cancelled the Stripe subscription")
    if manifest.failures:
        manifest.notes.append("account kept so the closure can be retried")
        return manifest, cancelled
    await _delete_open_account_state(user_id, manifest)
    await _delete_sign_in_records(user_id, manifest)
    manifest.notes.append("closed the account: sign-in records deleted, billing record kept")
    logger.info("account closed", extra={"user_id": user_id})
    return manifest, cancelled
