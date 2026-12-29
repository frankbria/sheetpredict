"""The Academic plan's 12-month re-check (owner's rules, 2026-12-29).

Each Academic subscription is re-checked 12 months after it qualified
(`Subscription.academic_qualified_at`, stamped by the webhook in
`app/billing/academic.py`):

* 30 days before, the account gets a notice; 7 days before, a reminder. Signing in
  with the university Google account in that window renews it for 12 more months.
* At 12 months, unconfirmed: an account a university's Google Workspace manages
  (`academic_workspace` set) moves to Pro monthly from its next bill, with no
  proration, and is told so at once, before that bill. Any other account (a
  personal Google account on a university address, or no recorded domain) is
  handed to support, which handles it by hand. Nobody is moved automatically
  otherwise. The move is recorded as owed before Stripe is asked, and a later
  run finishes a switch or an email that failed, even after the webhook has taken
  the row off Academic.
* Nobody moves to Pro unless the notice went out at least 30 days earlier: a notice
  that could not be sent is not recorded, so the move waits for it. A notice sent
  late moves the date out to 30 days after it.

Run from `apps/backend` (daily on staging, by `.github/workflows/academic-recheck.yml`):

    MONGODB_URI=... MONGODB_DB=... PYTHONPATH=. uv run python -m app.billing.academic_recheck [--apply]

Without `--apply` it is a dry run: it reads, decides and prints what it would do,
and writes, sends and charges nothing. `--apply` acts only where
`ACADEMIC_RECHECK_ENABLED` is "true". It prints counts only (no ids, no
addresses), because the scheduled run's output can land in a public issue.
Exit 0, or 1 when an action failed (counted by kind), or 2 for a missing setting.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from bson import ObjectId

from app.billing import stripe_client
from app.billing.academic import (
    _OWED_MOVE,
    record_academic_qualification,
    university_domain,
)
from app.config import SUPPORT_EMAIL, settings
from app.models.subscription import PlanTier, Subscription, SubscriptionStatus
from app.services import email_service
from app.utils.datetime import as_utc

logger = logging.getLogger(__name__)

TERM = timedelta(days=365)
NOTICE = timedelta(days=30)
REMINDER = timedelta(days=7)

#: An owed move to Pro and the due date it states. Not cleared by the webhook when
#: the row leaves Academic: a later run finishes the move and its email.
MOVE_OWED = "academic_pro_move_owed_at"
MOVE_DUE = "academic_pro_move_due"
#: The Stripe subscription the owed move is for, and when Stripe made it.
MOVE_SUBSCRIPTION = "academic_pro_move_subscription_id"
MOVE_SWITCHED = "academic_pro_move_switched_at"
_MOVE_FIELDS = dict.fromkeys(
    (MOVE_OWED, MOVE_DUE, MOVE_SUBSCRIPTION, MOVE_SWITCHED), ""
)
assert tuple(_MOVE_FIELDS) == _OWED_MOVE, "academic.py clears the same owed-move fields"

#: Prices the emails state, from the plan list (`lib/billing/plans.json`).
ACADEMIC_PRICE = "$8"
PRO_PRICE = "$29"


#: The count of moves owed from earlier runs.
OWED = "owed move to Pro"


class Action(StrEnum):
    STAMP = "stamp"  # Academic with no stamp: stamp it now (first sight)
    RENEW = "renew"  # signed in with the university account in the window
    NOTICE = "notice"
    REMINDER = "reminder"
    MOVE = "move to Pro"
    SUPPORT = "hand to support"
    WAIT = "nothing due"


@dataclass(frozen=True)
class Case:
    """What the re-check knows about one Academic subscription."""

    qualified_at: datetime | None
    workspace: str | None
    domain: str | None
    notice_sent_at: datetime | None = None
    reminder_sent_at: datetime | None = None
    handled_at: datetime | None = None
    verified_at: datetime | None = None
    verified_domain: str | None = None
    move_switched: bool = False

    @property
    def automatic(self) -> bool:
        """Only a Workspace account with a recorded domain moves without a person."""
        return bool(self.workspace and self.domain)


def due_date(case: Case) -> datetime | None:
    """When the account moves if unconfirmed: 12 months from qualifying, or 30 days
    after the notice if the notice went out late. None before any stamp."""
    if case.qualified_at is None:
        return None
    due = case.qualified_at + TERM
    if case.notice_sent_at is not None:
        due = max(due, case.notice_sent_at + NOTICE)
    return due


def _renewed(case: Case, term_end: datetime) -> bool:
    """A sign-in with a verified university address in the notice window or later."""
    if case.verified_at is None or case.verified_domain is None:
        return False
    return case.verified_at >= term_end - NOTICE


def decide(case: Case, now: datetime) -> Action:
    """The one thing to do for this subscription today."""
    due = due_date(case)
    if due is None or case.qualified_at is None:
        return Action.STAMP
    if case.move_switched:
        return Action.WAIT  # Stripe has made the move; only its email is owed
    # Renewal first: an account handed to support that then signs in is confirmed.
    if _renewed(case, case.qualified_at + TERM):
        return Action.RENEW
    if case.handled_at is not None:
        return Action.WAIT
    if case.notice_sent_at is None:
        return Action.NOTICE if now >= due - NOTICE else Action.WAIT
    if now >= due:
        return Action.MOVE if case.automatic else Action.SUPPORT
    if case.reminder_sent_at is None and now >= due - REMINDER:
        return Action.REMINDER
    return Action.WAIT


# ---------------------------------------------------------------- emails


def _day(when: datetime) -> str:
    return f"{when.day} {when:%B %Y}"


def _consequence(case: Case, due: datetime) -> str:
    if case.automatic:
        return (
            f"If we can't confirm it by then, your plan moves to Pro at {PRO_PRICE} a "
            f"month from your next monthly bill after {_day(due)}."
        )
    return (
        "If we can't confirm it by then, our support team will contact you before "
        "anything changes."
    )


def notice_email(case: Case, due: datetime) -> tuple[str, str]:
    """The 30-day notice, as the owner approved it."""
    domain = case.domain or "your university"
    keep = (
        " Your models, datasets and settings stay as they are. You can cancel at any "
        "time in Settings → Billing."
        if case.automatic
        else ""
    )
    body = (
        "Hello,\n\n"
        f"Your SheetPredict Academic plan comes up for its yearly check on {_day(due)}. "
        "We confirm once a year that Academic subscribers are still at a university.\n\n"
        f"To keep Academic at {ACADEMIC_PRICE} a month, sign in to SheetPredict once "
        f"before {_day(due)} with your university Google account ({domain}). That's "
        "all: there's nothing to fill in.\n\n"
        f"{_consequence(case, due)}{keep}\n\n"
        "If you've left the university, or your university account works differently, "
        f"write to {SUPPORT_EMAIL} and we'll sort it out.\n\n"
        "The SheetPredict team\n"
    )
    return f"Confirm your Academic plan by {_day(due)}", body


def reminder_email(case: Case, due: datetime) -> tuple[str, str]:
    """The 7-day reminder, as the owner approved it."""
    domain = case.domain or "your university"
    tail = (
        f" You can cancel at any time in Settings → Billing, or write to {SUPPORT_EMAIL} "
        "if anything doesn't work."
        if case.automatic
        else f" Questions: {SUPPORT_EMAIL}."
    )
    body = (
        "Hello,\n\n"
        "A reminder: please sign in to SheetPredict with your university Google "
        f"account ({domain}) before {_day(due)} to keep your Academic plan at "
        f"{ACADEMIC_PRICE} a month.\n\n"
        f"{_consequence(case, due)}{tail}\n\n"
        "The SheetPredict team\n"
    )
    return "7 days left to confirm your Academic plan", body


def moved_email(due: datetime, charge_on: datetime | None) -> tuple[str, str]:
    """Sent when the move is made, before the first Pro charge."""
    charge = _day(charge_on) if charge_on else "your next billing date"
    body = (
        "Hello,\n\n"
        f"We couldn't confirm your university account by {_day(due)}, so your "
        f"SheetPredict plan is now Pro. Your next bill, on {charge}, will be "
        f"{PRO_PRICE} a month instead of {ACADEMIC_PRICE}. Nothing has been charged "
        "yet, and your models, datasets and settings are unchanged.\n\n"
        "To go back to Academic, sign in with your university Google account and "
        "choose Academic in Settings → Billing. To stop paying, cancel there before "
        f"{charge}. Questions: {SUPPORT_EMAIL}.\n\n"
        "The SheetPredict team\n"
    )
    return "Your plan is now Pro", body


def support_email(user_id: str, case: Case, due: datetime) -> tuple[str, str]:
    """To support: an account the re-check will not move by itself."""
    reason = (
        "a personal Google account on a university address"
        if case.domain
        else "no recorded university domain"
    )
    body = (
        f"The Academic re-check for account {user_id} came due on {_day(due)} "
        f"without confirmation. It is {reason}, so it was not moved to Pro "
        "automatically. Please contact the account and decide by hand.\n"
    )
    return "Academic re-check needs a person", body


# ---------------------------------------------------------------- reading


#: Academic, billed and not ending (PAST_DUE included: a subscription in dunning
#: still renews, and the move only changes the price of its next bill): a subscription set to cancel at period end
#: brings no further bill, so it gets no notice and is never moved. If the
#: customer takes the cancellation back, it is re-checked from then on, and a
#: move still needs a notice 30 days before it.
_ACADEMIC_ROWS = {
    "plan_tier": PlanTier.ACADEMIC.value,
    "status": {
        "$in": [SubscriptionStatus.ACTIVE.value, SubscriptionStatus.PAST_DUE.value]
    },
    "cancel_at_period_end": {"$ne": True},
}


def _when(raw: Any) -> datetime | None:
    return as_utc(raw) if isinstance(raw, datetime) else None


async def _account(user_id: str) -> dict[str, Any]:
    if not ObjectId.is_valid(user_id):
        return {}
    users = Subscription.get_motor_collection().database["users"]
    fields = {
        "email": 1,
        "verified_email": 1,
        "verified_email_at": 1,
        "verified_email_workspace": 1,
    }
    return await users.find_one({"_id": ObjectId(user_id)}, fields) or {}


def case_of(row: dict[str, Any], account: dict[str, Any]) -> Case:
    """The re-check's view of a subscription row and its `users` row."""
    return Case(
        qualified_at=_when(row.get("academic_qualified_at")),
        workspace=row.get("academic_workspace"),
        domain=row.get("academic_domain"),
        notice_sent_at=_when(row.get("academic_notice_sent_at")),
        reminder_sent_at=_when(row.get("academic_reminder_sent_at")),
        handled_at=_when(row.get("academic_handled_at")),
        verified_at=_when(account.get("verified_email_at")),
        verified_domain=university_domain(account.get("verified_email")),
        move_switched=row.get(MOVE_SWITCHED) is not None,
    )


# ---------------------------------------------------------------- acting


async def _mark(row: dict[str, Any], update: dict[str, Any]) -> bool:
    """Write the step on the row, only if it is still the same qualification.

    False when the row changed under the run (a renewal, a cancellation, a new
    subscription): the step is then not taken.
    """
    result = await Subscription.get_motor_collection().update_one(
        {
            "_id": row["_id"],
            "academic_qualified_at": row.get("academic_qualified_at"),
            **_ACADEMIC_ROWS,
        },
        update,
    )
    return result.matched_count == 1


def _key(kind: str, row: dict[str, Any]) -> str:
    """One message of each kind per subscription and qualification."""
    stamp = _when(row.get("academic_qualified_at"))
    return f"academic-{kind}:{row.get('stripe_subscription_id')}:{stamp.isoformat() if stamp else ''}"


async def _mail(
    to: str | None, kind: str, row: dict[str, Any], message: tuple[str, str]
) -> bool:
    if not to:
        return False
    subject, text = message
    return await email_service.send(to, subject, text, idempotency_key=_key(kind, row))


async def _renew(row: dict[str, Any], account: dict[str, Any]) -> bool:
    """Restamp from the sign-in that confirmed the university account."""
    return await _mark(
        row,
        {
            "$set": {
                "academic_qualified_at": _when(account.get("verified_email_at")),
                "academic_domain": university_domain(account.get("verified_email")),
                "academic_workspace": account.get("verified_email_workspace"),
            },
            "$unset": {
                "academic_notice_sent_at": "",
                "academic_reminder_sent_at": "",
                "academic_handled_at": "",
                **_MOVE_FIELDS,
            },
        },
    )


async def _notify(
    row: dict[str, Any],
    account: dict[str, Any],
    case: Case,
    now: datetime,
    reminder: bool,
) -> bool:
    due = (
        max(due_date(case) or now, now + NOTICE)
        if not reminder
        else due_date(case) or now
    )
    message = reminder_email(case, due) if reminder else notice_email(case, due)
    kind = "reminder" if reminder else "notice"
    if not await _mail(account.get("email"), kind, row, message):
        return False
    return await _mark(row, {"$set": {f"academic_{kind}_sent_at": now}})


async def _move(row: dict[str, Any], case: Case, now: datetime) -> bool:
    """Record the move as owed, then make it.

    The owed marker is written first and is not one of the fields the webhook
    clears when the row leaves Academic, so a switch or an email that fails here is
    finished by a later run (`finish_move`), whatever the row's tier is by then.
    """
    owed = {
        MOVE_OWED: now,
        MOVE_DUE: due_date(case) or now,
        MOVE_SUBSCRIPTION: row.get("stripe_subscription_id"),
        "academic_handled_at": now,
    }
    if not await _mark(row, {"$set": owed}):
        return False
    return await finish_move(row["_id"])


def _move_is_stale(row: dict[str, Any]) -> bool:
    """The owed move no longer applies: the row holds another subscription
    (cancelled and bought again), was cancelled or set to end, or is on a plan
    other than Academic or Pro. None of these brings the Pro bill the move was for."""
    return (
        not row.get(MOVE_SUBSCRIPTION)
        or row.get("stripe_subscription_id") != row.get(MOVE_SUBSCRIPTION)
        or row.get("status") == SubscriptionStatus.CANCELED.value
        or row.get("cancel_at_period_end") is True
        or row.get("plan_tier") not in (PlanTier.ACADEMIC.value, PlanTier.PRO.value)
    )


def _moved_without_us(row: dict[str, Any]) -> bool:
    """On Pro, but not by this move (the customer chose it): nothing to tell them."""
    return row.get("plan_tier") == PlanTier.PRO.value and row.get(MOVE_SWITCHED) is None


async def _drop_move(row: dict[str, Any]) -> None:
    """Forget an owed move. One Stripe never made also clears that subscription's
    re-check progress, so if it comes back in scope it starts with a fresh notice."""
    unset = dict(_MOVE_FIELDS)
    if row.get(MOVE_SWITCHED) is None and row.get("stripe_subscription_id") == row.get(
        MOVE_SUBSCRIPTION
    ):
        unset |= dict.fromkeys(
            (
                "academic_notice_sent_at",
                "academic_reminder_sent_at",
                "academic_handled_at",
            ),
            "",
        )
    await Subscription.get_motor_collection().update_one(
        {"_id": row["_id"]}, {"$unset": unset}
    )


async def _switch(row: dict[str, Any]) -> bool:
    """Ask Stripe for the move unless it is already made; record that it was."""
    if row.get(MOVE_SWITCHED) is not None:
        return True
    price = stripe_client.price_for(PlanTier.PRO, "month")
    if not price:
        return False
    subscription_id = row[MOVE_SUBSCRIPTION]
    await stripe_client.switch_subscription_price(subscription_id, price)
    await Subscription.get_motor_collection().update_one(
        {"_id": row["_id"], MOVE_SUBSCRIPTION: subscription_id},
        {"$set": {MOVE_SWITCHED: datetime.now(UTC)}},
    )
    return True


async def _send_moved(row: dict[str, Any]) -> bool:
    """The "Your plan is now Pro" email for a move Stripe made."""
    account = await _account(row["user_id"])
    due = _when(row.get(MOVE_DUE)) or _when(row.get(MOVE_OWED)) or datetime.now(UTC)
    message = moved_email(due, _when(row.get("current_period_end")))
    key = f"academic-moved:{row[MOVE_SUBSCRIPTION]}:{due.isoformat()}"
    to = account.get("email")
    if to and await email_service.send(to, *message, idempotency_key=key):
        return True
    logger.error("Academic re-check owes a moved-to-Pro email it could not send")
    return False


async def finish_move(row_id: Any) -> bool:
    """Make an owed move: switch to Pro if not yet switched, then email the customer.

    A stale move (see `_move_is_stale`) or one the customer made themselves is
    dropped without a switch or an email. Otherwise the marker goes only when the
    email went out.
    """
    row = await Subscription.get_motor_collection().find_one(
        {"_id": row_id, MOVE_OWED: {"$exists": True}}
    )
    if row is None:
        return True
    if _move_is_stale(row) or _moved_without_us(row):
        await _drop_move(row)
        return True
    if not await _switch(row) or not await _send_moved(row):
        return False
    await Subscription.get_motor_collection().update_one(
        {"_id": row_id}, {"$unset": _MOVE_FIELDS}
    )
    return True


async def _hand_to_support(row: dict[str, Any], case: Case, now: datetime) -> bool:
    message = support_email(row["user_id"], case, due_date(case) or now)
    if not await _mail(SUPPORT_EMAIL, "support", row, message):
        return False
    return await _mark(row, {"$set": {"academic_handled_at": now}})


async def act(
    action: Action,
    row: dict[str, Any],
    account: dict[str, Any],
    case: Case,
    now: datetime,
) -> bool:
    """Do one action. True when done; False when it could not be done today."""
    if action is Action.STAMP:
        await record_academic_qualification(row["user_id"])
        return True
    if action is Action.RENEW:
        return await _renew(row, account)
    if action in (Action.NOTICE, Action.REMINDER):
        return await _notify(
            row, account, case, now, reminder=action is Action.REMINDER
        )
    if action is Action.MOVE:
        return await _move(row, case, now)
    if action is Action.SUPPORT:
        return await _hand_to_support(row, case, now)
    return True


# ---------------------------------------------------------------- the run


async def run(
    apply: bool, now: datetime | None = None
) -> tuple[Counter[str], Counter[str]]:
    """Decide (and, with `apply`, act on) every Academic subscription.

    Returns what was due, by action, and what failed, by action. A failure in one
    row is counted and the run goes on to the next.
    """
    now = now or datetime.now(UTC)
    due: Counter[str] = Counter()
    failed: Counter[str] = Counter()
    async for row in Subscription.get_motor_collection().find(_ACADEMIC_ROWS):
        account = await _account(row["user_id"])
        case = case_of(row, account)
        action = decide(case, now)
        due[action.value] += 1
        if not apply or action is Action.WAIT:
            continue
        try:
            done = await act(action, row, account, case, now)
        except Exception as exc:  # noqa: BLE001 - counted by class, the run goes on
            logger.error(
                "Academic re-check %s failed: %s", action.value, type(exc).__name__
            )
            done = False
        if not done:
            failed[action.value] += 1
    await _finish_owed_moves(apply, now, due, failed)
    return due, failed


async def _finish_owed_moves(
    apply: bool, now: datetime, due: Counter[str], failed: Counter[str]
) -> None:
    """Retry moves an earlier run recorded but could not finish (switch or email)."""
    earlier = {MOVE_OWED: {"$exists": True, "$lt": now}}
    async for row in Subscription.get_motor_collection().find(earlier, {"_id": 1}):
        due[OWED] += 1
        if not apply:
            continue
        try:
            done = await finish_move(row["_id"])
        except Exception as exc:  # noqa: BLE001 - counted by class, the run goes on
            logger.error("Academic re-check owed move failed: %s", type(exc).__name__)
            done = False
        if not done:
            failed[OWED] += 1


def report(due: Counter[str], failed: Counter[str], applied: bool) -> list[str]:
    """The run's output: counts only."""
    lines = [
        f"academic subscriptions: {sum(n for name, n in due.items() if name != OWED)}",
        f"applied: {'yes' if applied else 'no (dry run)'}",
    ]
    lines += [f"{action.value}: {due[action.value]}" for action in Action]
    lines.append(f"{OWED}: {due[OWED]}")
    lines += [f"failed {name}: {count}" for name, count in sorted(failed.items())]
    return lines


async def main(argv: list[str]) -> int:
    from beanie import init_beanie
    from motor.motor_asyncio import AsyncIOMotorClient

    from app.models.registry import DOCUMENT_MODELS

    uri, db_name = os.getenv("MONGODB_URI"), os.getenv("MONGODB_DB")
    if not uri or not db_name:
        print(
            "missing settings: "
            + ", ".join(
                n for n, v in (("MONGODB_URI", uri), ("MONGODB_DB", db_name)) if not v
            )
        )
        return 2
    apply = "--apply" in argv
    if apply and not settings.ACADEMIC_RECHECK_ENABLED:
        print(
            "academic re-check is switched off (ACADEMIC_RECHECK_ENABLED): reading only"
        )
        apply = False
    client: AsyncIOMotorClient[dict[str, Any]] = AsyncIOMotorClient(uri)
    try:
        await init_beanie(database=client[db_name], document_models=DOCUMENT_MODELS)
        due, failed = await run(apply)
    except Exception as exc:  # noqa: BLE001 - the class only: output may be public
        print(f"the academic re-check did not finish: {type(exc).__name__}")
        return 3
    finally:
        client.close()
    print("\n".join(report(due, failed, apply)))
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(asyncio.run(main(sys.argv[1:])))
