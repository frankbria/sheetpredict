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
)


async def _verified_account(user_id: str) -> dict:
    """The `users` row's verified-address fields, or {} for a non-ObjectId id."""
    if not ObjectId.is_valid(user_id):
        return {}
    users = Subscription.get_motor_collection().database["users"]
    projection = {"verified_email": 1, "verified_email_workspace": 1}
    return await users.find_one({"_id": ObjectId(user_id)}, projection) or {}


async def record_academic_qualification(user_id: str) -> None:
    """Stamp, once, when and how the tenant qualified for Academic.

    First write wins (the filter matches only an unstamped row), so a later
    subscription event never moves the 12-month clock. The domain and Workspace come
    from the provider-verified record that the checkout's eligibility check read.
    Never raises: the webhook must still record the subscription.
    """
    try:
        account = await _verified_account(user_id)
        stamp = {
            "academic_qualified_at": datetime.now(UTC),
            "academic_domain": university_domain(account.get("verified_email")),
            "academic_workspace": account.get("verified_email_workspace"),
        }
        await Subscription.get_motor_collection().update_one(
            {"user_id": user_id, "academic_qualified_at": None}, {"$set": stamp}
        )
    except Exception:
        logger.warning("Failed to record the Academic qualification", exc_info=True)


async def forget_academic_qualification(user_id: str) -> None:
    """Clear the stamp once the tenant is no longer on Academic. Never raises."""
    try:
        await Subscription.get_motor_collection().update_one(
            {"user_id": user_id}, {"$unset": dict.fromkeys(_QUALIFICATION_FIELDS, "")}
        )
    except Exception:
        logger.warning("Failed to clear the Academic qualification", exc_info=True)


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
