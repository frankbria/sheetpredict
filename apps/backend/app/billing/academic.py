"""Who may buy the Academic plan: an account with a verified university address.

The address comes from the sign-in provider, never from the user: the frontend
records it on the NextAuth `users` row as `verified_email` only when the provider
says the address is verified (Google's `email_verified`; see
`apps/frontend/lib/verified-email.ts`). A typed or unverified address never counts.

A domain is a university's when it sits under an academic suffix (`.edu`, or
`ac.<country>` / `edu.<country>`: `ox.ac.uk`, `unimelb.edu.au`, `u-tokyo.ac.jp`), or
when it or a parent domain is in `university_domains.txt`, the world list of
university domains (`ethz.ch`, `tum.de`, `utoronto.ca`; source and licence in its
header and in NOTICE). A university in neither writes to support, which can sell the
plan by hand; nothing here guesses.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from bson import ObjectId

from app.models.subscription import PlanTier, Subscription, SubscriptionStatus

logger = logging.getLogger(__name__)

_ACADEMIC_SECOND_LEVEL = frozenset({"ac", "edu"})
_DOMAIN_LIST = Path(__file__).with_name("university_domains.txt")


@cache
def listed_university_domains() -> frozenset[str]:
    """The domains in `university_domains.txt`, read once per process."""
    lines = _DOMAIN_LIST.read_text(encoding="utf-8").splitlines()
    return frozenset(line for line in lines if line and not line.startswith("#"))


def _is_listed(labels: list[str]) -> bool:
    """Whether the domain, or any parent domain of it, is in the list."""
    listed = listed_university_domains()
    return any(".".join(labels[i:]) in listed for i in range(len(labels) - 1))


def university_domain(address: str | None) -> str | None:
    """The address's domain when it is a university's, else None."""
    if not address or address.count("@") != 1:
        return None
    domain = address.rsplit("@", 1)[1].strip().lower().rstrip(".")
    labels = domain.split(".")
    if len(labels) < 2 or not all(labels):
        return None
    if labels[-1] == "edu":
        return domain
    country_coded = len(labels) >= 3 and len(labels[-1]) == 2
    if country_coded and labels[-2] in _ACADEMIC_SECOND_LEVEL:
        return domain
    return domain if _is_listed(labels) else None


async def verified_university_domain(user_id: str) -> str | None:
    """The university domain of the account's provider-verified address, if any.

    None for an id with no `users` row (the development and test identities are not
    ObjectIds) and for an account whose sign-in never reported a verified address.
    """
    return university_domain((await _verified_account(user_id)).get("verified_email"))


_QUALIFICATION_FIELDS = (
    "academic_qualified_at",
    "academic_domain",
    "academic_workspace",
    "academic_subscription_id",
)
#: The re-check's progress (`app/billing/academic_recheck.py`): cleared with the
#: stamp, and cleared when a new subscription is stamped.
_RECHECK_PROGRESS = (
    "academic_notice_sent_at",
    "academic_reminder_sent_at",
    "academic_handled_at",
)
#: An owed move to Pro (`academic_recheck.finish_move`). Kept when the row leaves
#: Academic, so the move's email still goes out, but cleared by a new stamp: a
#: move recorded for an earlier qualification must never act on this one.
_OWED_MOVE = (
    "academic_pro_move_owed_at",
    "academic_pro_move_due",
    "academic_pro_move_subscription_id",
    "academic_pro_move_switched_at",
)


async def _verified_account(user_id: str) -> dict[str, Any]:
    """The `users` row's verified-address fields, or {} for a non-ObjectId id."""
    if not ObjectId.is_valid(user_id):
        return {}
    users = Subscription.get_motor_collection().database["users"]
    projection = {"verified_email": 1, "verified_email_workspace": 1}
    return await users.find_one({"_id": ObjectId(user_id)}, projection) or {}


# A row is on Academic now: the tier says so and it is not cancelled. Both helpers
# re-check this in their own filter, so a hook that runs late (two events for one
# tenant in flight at once) cannot stamp a row a newer event moved off Academic, nor
# clear a stamp a newer Academic event wrote.
_ON_ACADEMIC = {
    "plan_tier": PlanTier.ACADEMIC.value,
    "status": {"$ne": SubscriptionStatus.CANCELED.value},
}
_OFF_ACADEMIC = {
    "$or": [
        {"plan_tier": {"$ne": PlanTier.ACADEMIC.value}},
        {"status": SubscriptionStatus.CANCELED.value},
    ]
}


async def record_academic_qualification(user_id: str) -> None:
    """Stamp when and how the tenant qualified for Academic, once per subscription.

    The stamp names the Stripe subscription it was made for. It is written when the
    row is on Academic and either unstamped or stamped for another subscription, so
    a later event on the same subscription never moves the 12-month clock, and a new
    purchase qualifies afresh even where a cancellation reached this row without the
    webhook (the daily reconciliation). The domain and Workspace come from the
    provider-verified record as it stands when the webhook applies the event. Never
    raises: the webhook must still record the subscription; a failure is an ERROR.
    """
    try:
        account = await _verified_account(user_id)
        stamp = {
            "academic_qualified_at": datetime.now(UTC),
            "academic_domain": university_domain(account.get("verified_email")),
            "academic_workspace": account.get("verified_email_workspace"),
        }
        literal = {name: {"$literal": value} for name, value in stamp.items()}
        unstamped_here = {
            "$or": [
                {"academic_qualified_at": None},
                {
                    "$expr": {
                        "$ne": ["$academic_subscription_id", "$stripe_subscription_id"]
                    }
                },
            ]
        }
        await Subscription.get_motor_collection().update_one(
            {"user_id": user_id, **_ON_ACADEMIC, **unstamped_here},
            [
                {
                    "$set": {
                        **literal,
                        "academic_subscription_id": "$stripe_subscription_id",
                    }
                },
                # A new qualification starts its re-check afresh: progress or an
                # owed move left by an earlier one must not act on this one.
                {"$unset": [*_RECHECK_PROGRESS, *_OWED_MOVE]},
            ],
        )
    except Exception:
        logger.error("Failed to record the Academic qualification", exc_info=True)


async def forget_academic_qualification(user_id: str) -> None:
    """Clear the stamp of a row no longer on Academic. Never raises."""
    try:
        await Subscription.get_motor_collection().update_one(
            {"user_id": user_id, **_OFF_ACADEMIC},
            {"$unset": dict.fromkeys(_QUALIFICATION_FIELDS + _RECHECK_PROGRESS, "")},
        )
    except Exception:
        logger.error("Failed to clear the Academic qualification", exc_info=True)


async def track_academic_qualification(
    user_id: str, tier: PlanTier | None, status_: SubscriptionStatus | None
) -> None:
    """Keep the stamp in step with an applied subscription event.

    A cancellation or a move to another tier clears it, so a later Academic purchase
    qualifies afresh; an event naming ACADEMIC stamps it if unstamped; an event with
    neither (no price, no cancellation) leaves it alone.
    """
    leaving = status_ is SubscriptionStatus.CANCELED or tier not in (
        None,
        PlanTier.ACADEMIC,
    )
    if leaving:
        await forget_academic_qualification(user_id)
    elif tier is PlanTier.ACADEMIC:
        await record_academic_qualification(user_id)
