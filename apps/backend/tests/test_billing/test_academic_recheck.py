"""The Academic 12-month re-check: what it decides, what it says, and what it does.

The rules are the owner's (2026-12-29): a notice 30 days before, a reminder 7 days
before, renewal by signing in with the university account, a move to Pro from the
next bill for Workspace accounts only, support by hand for everyone else, and no
move unless the notice went out at least 30 days earlier.
"""

from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId

from app.billing import academic_recheck, stripe_client
from app.billing.academic_recheck import (
    NOTICE,
    TERM,
    Action,
    Case,
    decide,
    due_date,
    moved_email,
    notice_email,
    reminder_email,
    report,
    run,
)
from app.config import settings
from app.models.subscription import PlanTier, Subscription, SubscriptionStatus

QUALIFIED = datetime(2027, 1, 10, tzinfo=UTC)
DUE = QUALIFIED + TERM


def _case(**fields) -> Case:
    base = {"qualified_at": QUALIFIED, "workspace": "ox.ac.uk", "domain": "ox.ac.uk"}
    return Case(**{**base, **fields})


# ------------------------------------------------------------------ decide


class TestDecide:
    def test_an_unstamped_subscription_is_stamped_on_first_sight(self):
        assert decide(_case(qualified_at=None), QUALIFIED) is Action.STAMP

    def test_nothing_is_due_before_the_notice_window(self):
        assert decide(_case(), DUE - NOTICE - timedelta(days=1)) is Action.WAIT

    def test_the_notice_is_due_30_days_before(self):
        assert decide(_case(), DUE - NOTICE) is Action.NOTICE

    def test_a_late_notice_is_still_sent_after_the_due_date(self):
        assert decide(_case(), DUE + timedelta(days=3)) is Action.NOTICE

    def test_the_reminder_is_due_7_days_before(self):
        case = _case(notice_sent_at=DUE - NOTICE)
        assert decide(case, DUE - timedelta(days=8)) is Action.WAIT
        assert decide(case, DUE - timedelta(days=7)) is Action.REMINDER

    def test_a_workspace_account_moves_at_the_due_date(self):
        case = _case(
            notice_sent_at=DUE - NOTICE, reminder_sent_at=DUE - timedelta(days=7)
        )
        assert decide(case, DUE - timedelta(seconds=1)) is Action.WAIT
        assert decide(case, DUE) is Action.MOVE

    def test_a_personal_account_goes_to_support_never_to_pro(self):
        case = _case(workspace=None, notice_sent_at=DUE - NOTICE)
        assert decide(case, DUE) is Action.SUPPORT

    def test_an_account_with_no_domain_goes_to_support(self):
        case = _case(domain=None, notice_sent_at=DUE - NOTICE)
        assert decide(case, DUE) is Action.SUPPORT

    def test_no_move_without_a_notice(self):
        assert decide(_case(), DUE + timedelta(days=60)) is Action.NOTICE

    def test_a_late_notice_moves_the_date_to_30_days_after_it(self):
        late = DUE + timedelta(days=10)
        case = _case(notice_sent_at=late)
        assert due_date(case) == late + NOTICE
        assert decide(case, late + NOTICE - timedelta(seconds=1)) is not Action.MOVE
        assert decide(case, late + NOTICE) is Action.MOVE

    def test_a_sign_in_in_the_window_renews(self):
        case = _case(
            notice_sent_at=DUE - NOTICE,
            verified_at=DUE - timedelta(days=5),
            verified_domain="ox.ac.uk",
        )
        assert decide(case, DUE) is Action.RENEW

    def test_a_sign_in_before_the_window_does_not_renew(self):
        case = _case(
            verified_at=DUE - NOTICE - timedelta(days=1), verified_domain="ox.ac.uk"
        )
        assert decide(case, DUE - NOTICE) is Action.NOTICE

    def test_a_sign_in_without_a_university_address_does_not_renew(self):
        case = _case(verified_at=DUE - timedelta(days=5), verified_domain=None)
        assert decide(case, DUE - NOTICE) is Action.NOTICE

    def test_a_handled_account_is_left_alone(self):
        case = _case(notice_sent_at=DUE - NOTICE, handled_at=DUE)
        assert decide(case, DUE + timedelta(days=5)) is Action.WAIT


# ------------------------------------------------------------------ wording


class TestEmails:
    def test_the_notice_states_both_prices_the_date_and_how_to_stay(self):
        subject, body = notice_email(_case(), DUE)
        assert subject == "Confirm your Academic plan by 10 January 2028"
        assert "$8 a month" in body and "Pro at $29 a month" in body
        assert "university Google account (ox.ac.uk)" in body
        assert "support@sheetpredict.app" in body

    def test_a_personal_account_is_promised_support_not_a_move(self):
        _, body = notice_email(_case(workspace=None), DUE)
        assert "our support team will contact you before anything changes" in body
        assert "$29" not in body

    def test_the_reminder_states_the_date(self):
        subject, body = reminder_email(_case(), DUE)
        assert subject == "7 days left to confirm your Academic plan"
        assert "before 10 January 2028" in body

    def test_the_moved_email_states_the_price_and_the_charge_date(self):
        subject, body = moved_email(DUE, DUE + timedelta(days=12))
        assert subject == "Your plan is now Pro"
        assert "on 22 January 2028, will be $29 a month instead of $8" in body
        assert "Nothing has been charged yet" in body

    def test_the_prices_match_the_plan_list(self):
        import json
        from pathlib import Path

        plans = json.loads(
            (Path(__file__).parents[3] / "frontend/lib/billing/plans.json").read_text()
        )
        price = {t["tier"]: t["price_usd_per_month"] for t in plans["tiers"]}
        assert academic_recheck.ACADEMIC_PRICE == f"${price['academic']}"
        assert academic_recheck.PRO_PRICE == f"${price['pro']}"


def switched_stub(calls):
    async def _switch(subscription_id, price_id):
        calls.append((subscription_id, price_id))

    return _switch


def test_the_header_does_not_count_owed_moves_as_academic_subscriptions():
    from collections import Counter

    lines = report(
        Counter({"nothing due": 2, academic_recheck.OWED: 1}), Counter(), True
    )
    assert lines[0] == "academic subscriptions: 2"
    assert f"{academic_recheck.OWED}: 1" in lines


def test_the_report_holds_counts_only():
    from collections import Counter

    lines = report(Counter({"notice": 2}), Counter({"move to Pro": 1}), applied=False)
    assert "applied: no (dry run)" in lines
    assert "notice: 2" in lines
    assert "failed move to Pro: 1" in lines


# ------------------------------------------------------------------ the run


@pytest.fixture
def sent(monkeypatch):
    """Stand in for the mail provider; keep what was sent."""
    messages: list[dict] = []

    async def _send(to, subject, text, *, idempotency_key, headers=None):
        messages.append(
            {"to": to, "subject": subject, "text": text, "key": idempotency_key}
        )
        return True

    monkeypatch.setattr(academic_recheck.email_service, "send", _send)
    return messages


@pytest.fixture
def switched(monkeypatch):
    """Stand in for Stripe's price switch; keep what was asked."""
    calls: list[tuple[str, str]] = []

    async def _switch(subscription_id, price_id):
        calls.append((subscription_id, price_id))

    monkeypatch.setattr(stripe_client, "switch_subscription_price", _switch)
    monkeypatch.setattr(settings, "STRIPE_PRICE_PRO", "price_pro_month", raising=False)
    return calls


@pytest.fixture
async def academic(setup_database):
    """A real Academic subscription and `users` row. Returns a builder."""
    made: list[ObjectId] = []
    users = Subscription.get_motor_collection().database["users"]

    async def _make(account: dict | None = None, **row):
        user_id = ObjectId()
        made.append(user_id)
        await users.insert_one(
            {"_id": user_id, "email": "ada@ox.ac.uk", **(account or {})}
        )
        await Subscription.get_motor_collection().insert_one(
            {
                "user_id": str(user_id),
                "plan_tier": PlanTier.ACADEMIC.value,
                "status": SubscriptionStatus.ACTIVE.value,
                "stripe_subscription_id": f"sub_{user_id}",
                "current_period_end": DUE + timedelta(days=12),
                "academic_qualified_at": QUALIFIED,
                "academic_domain": "ox.ac.uk",
                "academic_workspace": "ox.ac.uk",
                **row,
            }
        )
        return str(user_id)

    yield _make
    for user_id in made:
        await users.delete_one({"_id": user_id})
        await Subscription.get_motor_collection().delete_many({"user_id": str(user_id)})


async def _row(user_id: str) -> dict:
    return await Subscription.get_motor_collection().find_one({"user_id": user_id})


pytestmark_async = pytest.mark.asyncio


@pytest.mark.asyncio
class TestRun:
    async def test_a_dry_run_writes_sends_and_switches_nothing(
        self, academic, sent, switched
    ):
        user = await academic(academic_notice_sent_at=DUE - NOTICE)

        due, failed = await run(apply=False, now=DUE)

        assert due["move to Pro"] >= 1
        assert not failed and not sent and not switched
        assert "academic_handled_at" not in await _row(user)

    async def test_the_notice_is_sent_and_recorded(self, academic, sent, switched):
        user = await academic()

        await run(apply=True, now=DUE - NOTICE)

        assert [m["subject"] for m in sent] == [
            "Confirm your Academic plan by 10 January 2028"
        ]
        assert sent[0]["to"] == "ada@ox.ac.uk"
        assert (await _row(user))["academic_notice_sent_at"] is not None

    async def test_a_notice_that_could_not_be_sent_is_not_recorded_so_nobody_moves(
        self, academic, monkeypatch, switched
    ):
        async def _refused(*args, **kwargs):
            return False

        monkeypatch.setattr(academic_recheck.email_service, "send", _refused)
        user = await academic()

        _, failed = await run(apply=True, now=DUE + timedelta(days=40))

        assert failed["notice"] == 1
        assert "academic_notice_sent_at" not in await _row(user)
        assert not switched

    async def test_a_workspace_account_is_moved_from_its_next_bill_and_told(
        self, academic, sent, switched
    ):
        user = await academic(
            academic_notice_sent_at=DUE - NOTICE,
            academic_reminder_sent_at=DUE - timedelta(days=7),
        )

        await run(apply=True, now=DUE)

        assert switched == [(f"sub_{user}", "price_pro_month")]
        assert [m["subject"] for m in sent] == ["Your plan is now Pro"]
        assert "on 22 January 2028, will be $29 a month" in sent[0]["text"]
        assert (await _row(user))["academic_handled_at"] is not None

    async def test_a_moved_email_that_fails_is_owed_and_sent_by_a_later_run(
        self, academic, monkeypatch, switched
    ):
        outcome = {"provider": False}
        delivered: list[dict] = []

        async def _flaky(to, subject, text, *, idempotency_key, headers=None):
            if outcome["provider"]:
                delivered.append({"to": to, "subject": subject, "key": idempotency_key})
            return outcome["provider"]

        monkeypatch.setattr(academic_recheck.email_service, "send", _flaky)
        user = await academic(academic_notice_sent_at=DUE - NOTICE)

        _, failed = await run(apply=True, now=DUE)
        assert failed["move to Pro"] == 1 and len(switched) == 1
        assert (await _row(user))[academic_recheck.MOVE_OWED] is not None

        # The webhook then moves the row to Pro and clears the Academic stamp.
        await Subscription.get_motor_collection().update_one(
            {"user_id": user},
            {
                "$set": {"plan_tier": PlanTier.PRO.value},
                "$unset": {"academic_qualified_at": "", "academic_handled_at": ""},
            },
        )
        outcome["provider"] = True
        due, failed = await run(apply=True, now=DUE + timedelta(days=1))

        assert due[academic_recheck.OWED] == 1 and not failed
        assert len(switched) == 1  # already Pro: not switched again
        assert [m["subject"] for m in delivered] == ["Your plan is now Pro"]
        assert academic_recheck.MOVE_OWED not in await _row(user)

    async def test_a_failed_switch_is_owed_and_made_by_a_later_run(
        self, academic, sent, switched, monkeypatch
    ):
        real_switch = stripe_client.switch_subscription_price

        async def _down(*args):
            raise stripe_client.BillingProviderError("down")

        monkeypatch.setattr(stripe_client, "switch_subscription_price", _down)
        user = await academic(academic_notice_sent_at=DUE - NOTICE)

        _, failed = await run(apply=True, now=DUE)
        assert failed["move to Pro"] == 1 and not sent
        assert (await _row(user))[academic_recheck.MOVE_OWED] is not None

        monkeypatch.setattr(stripe_client, "switch_subscription_price", real_switch)
        _, failed = await run(apply=True, now=DUE + timedelta(days=1))

        assert not failed
        assert switched == [(f"sub_{user}", "price_pro_month")]
        assert [m["subject"] for m in sent] == ["Your plan is now Pro"]

    async def test_a_renewal_cancels_a_move_stripe_has_not_made(
        self, academic, sent, switched, monkeypatch
    ):
        async def _down(*args):
            raise stripe_client.BillingProviderError("down")

        monkeypatch.setattr(stripe_client, "switch_subscription_price", _down)
        users = Subscription.get_motor_collection().database["users"]
        user = await academic(academic_notice_sent_at=DUE - NOTICE)
        await run(apply=True, now=DUE)

        signed_in = DUE + timedelta(hours=2)
        await users.update_one(
            {"_id": ObjectId(user)},
            {
                "$set": {
                    "verified_email": "ada@ox.ac.uk",
                    "verified_email_at": signed_in,
                }
            },
        )
        await run(apply=True, now=DUE + timedelta(days=1))

        row = await _row(user)
        assert academic_recheck.MOVE_OWED not in row
        assert "academic_handled_at" not in row and not sent

    async def test_an_owed_move_never_switches_a_subscription_bought_again(
        self, academic, sent, switched, monkeypatch
    ):
        async def _down(*args):
            raise stripe_client.BillingProviderError("down")

        monkeypatch.setattr(stripe_client, "switch_subscription_price", _down)
        user = await academic(academic_notice_sent_at=DUE - NOTICE)
        await run(apply=True, now=DUE)

        # Cancelled and bought again: the webhook writes the new subscription id
        # and stamps it afresh; the owed marker for the old one survives.
        await Subscription.get_motor_collection().update_one(
            {"user_id": user},
            {
                "$set": {
                    "stripe_subscription_id": "sub_bought_again",
                    "academic_qualified_at": DUE + timedelta(hours=1),
                },
                "$unset": {"academic_notice_sent_at": "", "academic_handled_at": ""},
            },
        )
        monkeypatch.setattr(
            stripe_client, "switch_subscription_price", switched_stub(switched)
        )
        _, failed = await run(apply=True, now=DUE + timedelta(days=1))

        assert not failed and not switched and not sent
        assert academic_recheck.MOVE_OWED not in await _row(user)

    async def test_a_renewal_after_the_switch_keeps_the_owed_email(
        self, academic, monkeypatch, switched
    ):
        outcome = {"provider": False}
        delivered: list[str] = []

        async def _flaky(to, subject, text, *, idempotency_key, headers=None):
            if outcome["provider"]:
                delivered.append(subject)
            return outcome["provider"]

        monkeypatch.setattr(academic_recheck.email_service, "send", _flaky)
        users = Subscription.get_motor_collection().database["users"]
        user = await academic(academic_notice_sent_at=DUE - NOTICE)
        await run(apply=True, now=DUE)  # switched; the email failed
        assert (await _row(user))[academic_recheck.MOVE_SWITCHED] is not None

        # Signs in before the webhook has moved the row to Pro.
        await users.update_one(
            {"_id": ObjectId(user)},
            {"$set": {"verified_email": "ada@ox.ac.uk", "verified_email_at": DUE}},
        )
        outcome["provider"] = True
        due, _ = await run(apply=True, now=DUE + timedelta(days=1))

        assert due["renew"] == 0
        assert delivered == ["Your plan is now Pro"]
        assert len(switched) == 1

    async def test_a_subscription_set_to_end_gets_no_notice_and_no_move(
        self, academic, sent, switched
    ):
        await academic(cancel_at_period_end=True)
        await academic(cancel_at_period_end=True, academic_notice_sent_at=DUE - NOTICE)

        due, _ = await run(apply=True, now=DUE)

        assert sum(due.values()) == 0
        assert not sent and not switched

    async def test_an_owed_move_is_dropped_when_the_subscription_is_set_to_end(
        self, academic, sent, switched, monkeypatch
    ):
        async def _down(*args):
            raise stripe_client.BillingProviderError("down")

        monkeypatch.setattr(stripe_client, "switch_subscription_price", _down)
        user = await academic(academic_notice_sent_at=DUE - NOTICE)
        await run(apply=True, now=DUE)
        await Subscription.get_motor_collection().update_one(
            {"user_id": user}, {"$set": {"cancel_at_period_end": True}}
        )
        monkeypatch.setattr(
            stripe_client, "switch_subscription_price", switched_stub(switched)
        )

        _, failed = await run(apply=True, now=DUE + timedelta(days=1))

        assert not failed and not switched and not sent
        row = await _row(user)
        assert academic_recheck.MOVE_OWED not in row
        # Stripe never moved it: if the cancellation is taken back, a fresh notice.
        assert "academic_handled_at" not in row and "academic_notice_sent_at" not in row

    async def test_a_customer_who_chose_pro_is_not_told_we_moved_them(
        self, academic, sent, switched, monkeypatch
    ):
        async def _down(*args):
            raise stripe_client.BillingProviderError("down")

        monkeypatch.setattr(stripe_client, "switch_subscription_price", _down)
        user = await academic(academic_notice_sent_at=DUE - NOTICE)
        await run(apply=True, now=DUE)
        await Subscription.get_motor_collection().update_one(
            {"user_id": user}, {"$set": {"plan_tier": PlanTier.PRO.value}}
        )
        monkeypatch.setattr(
            stripe_client, "switch_subscription_price", switched_stub(switched)
        )

        _, failed = await run(apply=True, now=DUE + timedelta(days=1))

        assert not failed and not switched and not sent
        assert academic_recheck.MOVE_OWED not in await _row(user)

    async def test_a_row_that_changed_under_the_run_is_not_counted_done(
        self, academic, sent, switched, monkeypatch
    ):
        user = await academic()

        async def _changed_meanwhile(row, update):
            await Subscription.get_motor_collection().update_one(
                {"user_id": user},
                {"$set": {"status": SubscriptionStatus.CANCELED.value}},
            )
            return await real_mark(row, update)

        real_mark = academic_recheck._mark
        monkeypatch.setattr(academic_recheck, "_mark", _changed_meanwhile)

        _, failed = await run(apply=True, now=DUE - NOTICE)

        assert failed["notice"] == 1
        assert "academic_notice_sent_at" not in await _row(user)

    async def test_an_account_handed_to_support_renews_when_it_signs_in(
        self, academic, sent, switched
    ):
        user = await academic(
            account={
                "verified_email": "ada@ox.ac.uk",
                "verified_email_at": DUE + timedelta(days=3),
            },
            academic_workspace=None,
            academic_notice_sent_at=DUE - NOTICE,
            academic_handled_at=DUE,
        )

        await run(apply=True, now=DUE + timedelta(days=4))

        row = await _row(user)
        assert "academic_handled_at" not in row
        assert row["academic_qualified_at"].replace(tzinfo=UTC) == DUE + timedelta(
            days=3
        )

    async def test_a_handled_account_is_not_moved_twice(self, academic, sent, switched):
        await academic(academic_notice_sent_at=DUE - NOTICE)

        await run(apply=True, now=DUE)
        await run(apply=True, now=DUE + timedelta(days=1))

        assert len(switched) == 1

    async def test_a_personal_account_goes_to_support_and_is_never_switched(
        self, academic, sent, switched
    ):
        user = await academic(
            academic_workspace=None, academic_notice_sent_at=DUE - NOTICE
        )

        await run(apply=True, now=DUE)

        assert not switched
        assert [m["to"] for m in sent] == ["support@sheetpredict.app"]
        assert user in sent[0]["text"]
        assert "ada@ox.ac.uk" not in sent[0]["text"]

    async def test_a_sign_in_in_the_window_renews_for_another_year(
        self, academic, sent, switched
    ):
        signed_in = DUE - timedelta(days=5)
        user = await academic(
            account={
                "verified_email": "ada@ox.ac.uk",
                "verified_email_at": signed_in,
                "verified_email_workspace": "ox.ac.uk",
            },
            academic_notice_sent_at=DUE - NOTICE,
        )

        await run(apply=True, now=DUE)

        row = await _row(user)
        assert not switched and not sent
        assert row["academic_qualified_at"].replace(tzinfo=UTC) == signed_in
        assert "academic_notice_sent_at" not in row

    async def test_an_unstamped_academic_row_is_stamped(self, academic, sent, switched):
        user = await academic(academic_qualified_at=None)

        await run(apply=True, now=DUE)

        assert (await _row(user))["academic_qualified_at"] is not None


@pytest.mark.asyncio
async def test_a_new_subscription_starts_its_recheck_afresh(academic, sent, switched):
    """Progress an earlier subscription left must not count as the new one's notice."""
    from app.billing.academic import record_academic_qualification

    user = await academic(
        academic_subscription_id="sub_the_old_one",
        academic_notice_sent_at=DUE - NOTICE,
        academic_reminder_sent_at=DUE - timedelta(days=7),
        academic_handled_at=DUE,
        academic_pro_move_owed_at=DUE,
        academic_pro_move_due=DUE,
        academic_pro_move_subscription_id="sub_the_old_one",
    )

    await record_academic_qualification(user)

    row = await _row(user)
    assert row["academic_subscription_id"] == f"sub_{user}"
    for field in (
        "academic_notice_sent_at",
        "academic_reminder_sent_at",
        "academic_handled_at",
        *academic_recheck._MOVE_FIELDS,
    ):
        assert field not in row


@pytest.mark.asyncio
async def test_a_missing_database_setting_is_named(monkeypatch, capsys):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    monkeypatch.setenv("MONGODB_DB", "x")

    assert await academic_recheck.main([]) == 2
    assert "missing settings: MONGODB_URI" in capsys.readouterr().out


class _FakeSubscription:
    def __init__(self, items):
        self.items = items
        self.modified: list[dict] = []

    def retrieve(self, subscription_id):
        items = self.items

        class _Obj:
            def to_dict(self):
                return {"id": subscription_id, "items": {"data": items}}

        return _Obj()

    def modify(self, subscription_id, **kwargs):
        self.modified.append({"id": subscription_id, **kwargs})


def _item(interval):
    return {
        "id": "si_1",
        "price": {"id": "price_academic", "recurring": {"interval": interval}},
    }


@pytest.mark.asyncio
async def test_the_switch_keeps_the_billing_date_and_carries_an_idempotency_key(
    monkeypatch,
):
    fake = _FakeSubscription([_item("month")])
    monkeypatch.setattr(
        stripe_client, "_client", lambda: type("S", (), {"Subscription": fake})
    )

    await stripe_client.switch_subscription_price("sub_1", "price_pro_month")

    assert fake.modified == [
        {
            "id": "sub_1",
            "items": [{"id": "si_1", "price": "price_pro_month"}],
            "proration_behavior": "none",
            "idempotency_key": "academic-switch:sub_1:price_pro_month",
        }
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "items", [[_item("year")], [_item("month"), _item("month")], []]
)
async def test_the_switch_refuses_anything_but_one_monthly_item(monkeypatch, items):
    fake = _FakeSubscription(items)
    monkeypatch.setattr(
        stripe_client, "_client", lambda: type("S", (), {"Subscription": fake})
    )

    with pytest.raises(stripe_client.UnsupportedSwitch):
        await stripe_client.switch_subscription_price("sub_1", "price_pro_month")
    assert fake.modified == []
