"""#494 AC2–AC5: who is told a job ended, what the message says, and what it never does.

Real Mongo throughout: the preference is a real document and the address comes from a real
row in the NextAuth `users` collection. Only the provider is replaced, at
`email_service.send`, so every assertion is on the message that would have gone out.
"""

import ast
import asyncio
import gc
import logging
import time
import warnings
from collections.abc import AsyncIterator, Coroutine
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from bson import ObjectId

from app.models.notification_preference import NotificationPreference
from app.services import email_service, job_mail_unsubscribe, job_notifications

ADDRESS = "analyst@customer.example"


@pytest.fixture
def outbox(monkeypatch) -> list[dict]:
    """A configured sender whose messages land in a list."""
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
    monkeypatch.setenv("EMAIL_FROM", "SheetPredict <jobs@mail.example>")
    sent: list[dict] = []

    async def deliver(
        to: str, subject: str, text: str, *, idempotency_key: str, headers: dict[str, str]
    ) -> bool:
        sent.append({"to": to, "subject": subject, "text": text, "key": idempotency_key, "headers": headers})
        return True

    monkeypatch.setattr(email_service, "send", deliver)
    return sent


@pytest_asyncio.fixture
async def account(setup_database):
    """A signed-up account as the NextAuth adapter stores it; yields its user id."""
    users = NotificationPreference.get_motor_collection().database["users"]
    user_id = ObjectId()
    await users.insert_one({"_id": user_id, "email": ADDRESS, "name": "An Analyst"})
    yield str(user_id)
    await users.delete_one({"_id": user_id})


class TestPreference:
    async def test_an_account_that_never_chose_gets_job_emails(self, setup_database):
        assert await job_notifications.wants_job_emails("someone") is True

    async def test_a_choice_is_stored_and_read_back(self, setup_database):
        await job_notifications.set_job_emails("someone", False)

        assert await job_notifications.wants_job_emails("someone") is False
        assert await job_notifications.wants_job_emails("someone-else") is True

    async def test_changing_a_choice_keeps_one_row(self, setup_database):
        await job_notifications.set_job_emails("someone", False)
        await job_notifications.set_job_emails("someone", True)

        rows = await NotificationPreference.find(NotificationPreference.user_id == "someone").to_list()
        assert [row.job_emails for row in rows] == [True]


class TestAFinishedJob:
    async def test_a_completed_job_mails_its_owner(self, account, outbox):
        await job_notifications.job_finished(account, 'Training "Churn"', job_id="m1", key="training-m1-completed")

        (message,) = outbox
        assert message["to"] == ADDRESS
        assert message["subject"] == 'Training "Churn" finished'
        assert 'Training "Churn" finished on SheetPredict.' in message["text"]
        assert message["key"] == "training-m1-completed"

    async def test_a_failed_job_mails_the_reason(self, account, outbox):
        await job_notifications.job_finished(
            account,
            "Your batch prediction",
            job_id="j1",
            failure_reason="The input file has no rows.",
            key="batch-j1-failed",
        )

        (message,) = outbox
        assert message["subject"] == "Your batch prediction failed"
        assert "Your batch prediction did not finish." in message["text"]
        assert "Reason: The input file has no rows." in message["text"]

    async def test_the_message_names_the_job_id_a_failure_reason_asks_for(self, account, outbox):
        # The generic reason reads "Quote this job's id to support".
        await job_notifications.job_finished(
            account, "Your training run", job_id="model_20261111_abc", failure_reason="Unexpected.", key="k1"
        )
        await job_notifications.job_finished(account, "Your training run", job_id="model_20261111_abc", key="k2")

        failed, finished = (message["text"] for message in outbox)
        assert "Job id: model_20261111_abc" in failed
        assert "Job id: model_20261111_abc" in finished

    async def test_the_message_links_the_app_and_says_how_to_stop(
        self, account, outbox, monkeypatch
    ):
        monkeypatch.setenv("PUBLIC_API_URL", "https://app.example/api/v1")

        await job_notifications.job_finished(account, "Your training run", job_id="job_1", key="k")

        text = outbox[0]["text"]
        assert "https://app.example\n" in text
        assert "https://app.example/settings" in text
        # The API's address appears only in the unsubscribe link.
        assert text.count("/api/v1") == text.count("/api/v1/users/unsubscribe/job-emails") == 1

    async def test_the_message_carries_a_one_click_unsubscribe_for_its_account(
        self, account, outbox, monkeypatch
    ):
        monkeypatch.setenv("PUBLIC_API_URL", "https://app.example/api/v1")

        await job_notifications.job_finished(account, "Your training run", job_id="job_1", key="k")

        message = outbox[0]
        page = "https://app.example/api/v1/users/unsubscribe/job-emails?token="
        assert message["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
        header = message["headers"]["List-Unsubscribe"]
        assert header.startswith(f"<{page}") and header.endswith(">")
        token = header[len(page) + 1 : -1]
        assert f"{page}{token}" in message["text"]
        link = job_mail_unsubscribe.read(token)
        assert link is not None and link.user_id == account

    async def test_without_a_public_address_the_message_carries_no_link(
        self, account, outbox, monkeypatch
    ):
        monkeypatch.delenv("PUBLIC_API_URL", raising=False)

        await job_notifications.job_finished(account, "Your training run", job_id="job_1", key="k")

        text = outbox[0]["text"]
        assert "http" not in text
        assert "Settings" in text
        assert outbox[0]["headers"] == {}

    async def test_a_label_cannot_break_the_subject_line(self, account, outbox):
        await job_notifications.job_finished(account, 'Training "a\r\nBcc: x"', job_id="job_1", key="k")

        assert "\n" not in outbox[0]["subject"]
        assert "\r" not in outbox[0]["subject"]

    async def test_a_long_label_is_cut_to_the_stated_length(self, account, outbox):
        # #1204: a model name or filename is user-typed (a filename may be 255 characters).
        name = "quarterly churn " * 20
        await job_notifications.job_finished(account, f'Training "{name}"', job_id="job_1", key="k")

        label = 'Training "' + name[:109] + "…"
        assert len(label) == job_notifications.MAX_LABEL_LENGTH == 120
        assert outbox[0]["subject"] == f"{label} finished"
        assert outbox[0]["text"].startswith(f"{label} finished on SheetPredict.")
        assert name not in outbox[0]["text"]

    async def test_a_label_of_exactly_the_stated_length_is_kept_whole(self, account, outbox):
        label = "x" * job_notifications.MAX_LABEL_LENGTH
        await job_notifications.job_finished(
            account, label, job_id="job_1", failure_reason="Unexpected.", key="k"
        )

        assert outbox[0]["subject"] == f"{label} failed"
        assert outbox[0]["text"].startswith(f"{label} did not finish.")

    async def test_the_body_names_the_job_on_one_line_too(self, account, outbox):
        await job_notifications.job_finished(account, 'Training "a\r\nb"', job_id="job_1", key="k")

        assert outbox[0]["text"].startswith('Training "a b" finished on SheetPredict.')


class TestWhoIsNotMailed:
    async def test_an_account_that_opted_out(self, account, outbox):
        await job_notifications.set_job_emails(account, False)

        await job_notifications.job_finished(account, "Your training run", job_id="job_1", key="k")

        assert outbox == []

    async def test_a_user_id_with_no_account_row(self, setup_database, outbox):
        await job_notifications.job_finished(str(ObjectId()), "Your training run", job_id="job_1", key="k")
        await job_notifications.job_finished("dev-user-default", "Your training run", job_id="job_1", key="k")

        assert outbox == []

    async def test_an_account_without_an_address(self, setup_database, outbox):
        users = NotificationPreference.get_motor_collection().database["users"]
        user_id = ObjectId()
        await users.insert_one({"_id": user_id, "name": "No Address"})
        try:
            await job_notifications.job_finished(str(user_id), "Your training run", job_id="job_1", key="k")
        finally:
            await users.delete_one({"_id": user_id})

        assert outbox == []

    async def test_nobody_when_mail_is_not_configured(self, account, outbox, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "")

        await job_notifications.job_finished(account, "Your training run", job_id="job_1", key="k")

        assert outbox == []


class TestAFailureToNotify:
    async def test_a_provider_error_is_swallowed_and_logged_by_class(
        self, account, outbox, monkeypatch, caplog
    ):
        async def explode(*_args, **_kwargs):
            raise RuntimeError(f"smtp says no to {ADDRESS}")

        monkeypatch.setattr(email_service, "send", explode)

        with caplog.at_level(logging.WARNING, logger=job_notifications.logger.name):
            await job_notifications.job_finished(account, "Your training run", job_id="job_1", key="k")

        assert "RuntimeError" in caplog.text
        assert ADDRESS not in caplog.text

    async def test_a_database_error_is_swallowed(self, account, outbox, monkeypatch):
        async def unreachable(_user_id: str) -> bool:
            raise ConnectionError("mongo is away")

        monkeypatch.setattr(job_notifications, "wants_job_emails", unreachable)

        await job_notifications.job_finished(account, "Your training run", job_id="job_1", key="k")

        assert outbox == []


# --- The background sender (#1205) -------------------------------------------------
#
# The stale-job reaper hands each owner's mail to a sender that runs beside the pass, at
# most MAX_SENDS_AT_ONCE at a time, so a pass never waits on the provider. These tests
# drive that sender directly; the reaper's use of it is in test_jobs_notify_their_owner.py.


@pytest.fixture(autouse=True)
async def _no_mail_left_in_flight():
    """A test that hands mail off drains it itself. Bounded, so a test that failed with
    a send still gated cannot hang its own teardown; and nothing may be left over."""
    yield
    assert await job_notifications.wait_for_mail(timeout=2.0) == 0


@pytest.fixture
async def gated_provider(monkeypatch) -> AsyncIterator[SimpleNamespace]:
    """A configured provider that answers nothing until the test opens `answer`, and
    counts how many sends were in flight at once. A test that ends without opening
    it still gets its sends drained."""
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
    monkeypatch.setenv("EMAIL_FROM", "SheetPredict <jobs@mail.example>")
    gate = SimpleNamespace(
        answer=asyncio.Event(), started=0, in_flight=0, most_in_flight=0, sent=[]
    )

    async def deliver(
        to: str, subject: str, text: str, *, idempotency_key: str, headers: dict[str, str]
    ) -> bool:
        gate.started += 1
        gate.in_flight += 1
        gate.most_in_flight = max(gate.most_in_flight, gate.in_flight)
        try:
            await gate.answer.wait()
            gate.sent.append(idempotency_key)
            return True
        finally:
            gate.in_flight -= 1

    monkeypatch.setattr(email_service, "send", deliver)
    yield gate
    gate.answer.set()
    await job_notifications.wait_for_mail()


async def _until(reached, seconds: float = 5.0) -> None:
    """Let the loop run until `reached()` is true: a bounded wall-clock wait that yields
    to I/O, never a fixed number of spins."""
    deadline = time.monotonic() + seconds
    while not reached():
        if time.monotonic() > deadline:
            raise AssertionError("the loop never got there")
        await asyncio.sleep(0.005)


def _training_mail(account: str, key: str) -> Coroutine[None, None, None]:
    return job_notifications.job_finished(account, "Your training run", job_id="j1", key=key)


class TestTheBackgroundSender:
    async def test_a_handed_off_notification_is_sent_without_waiting_for_it(
        self, account, gated_provider
    ):
        job_notifications.send_in_background(_training_mail(account, "k"))

        assert gated_provider.started == 0  # the hand-off itself did nothing
        await _until(lambda: gated_provider.started == 1)
        assert gated_provider.sent == []  # and the send is in flight, not awaited

        gated_provider.answer.set()
        assert await job_notifications.wait_for_mail() == 0
        assert gated_provider.sent == ["k"]

    async def test_at_most_four_sends_are_in_flight_at_once(self, account, gated_provider):
        for n in range(12):
            job_notifications.send_in_background(_training_mail(account, f"k{n}"))
        await _until(lambda: gated_provider.started == job_notifications.MAX_SENDS_AT_ONCE)

        assert gated_provider.in_flight == 4
        assert gated_provider.sent == []

        gated_provider.answer.set()
        assert await job_notifications.wait_for_mail() == 0
        assert len(gated_provider.sent) == 12
        assert gated_provider.most_in_flight == 4

    async def test_nothing_is_scheduled_when_mail_is_not_configured(
        self, account, monkeypatch
    ):
        monkeypatch.setenv("RESEND_API_KEY", "")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            job_notifications.send_in_background(_training_mail(account, "k"))
            await asyncio.sleep(0)

        assert await job_notifications.wait_for_mail(timeout=0) == 0
        assert not [w for w in caught if "never awaited" in str(w.message)]

    async def test_a_provider_that_raises_in_the_background_logs_its_class_only(
        self, account, monkeypatch, caplog
    ):
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
        monkeypatch.setenv("EMAIL_FROM", "SheetPredict <jobs@mail.example>")

        async def explode(*_args, **_kwargs):
            raise RuntimeError(f"smtp says no to {ADDRESS}")

        monkeypatch.setattr(email_service, "send", explode)
        job_notifications.send_in_background(_training_mail(account, "k"))

        with caplog.at_level(logging.WARNING, logger=job_notifications.logger.name):
            assert await job_notifications.wait_for_mail() == 0

        assert "RuntimeError" in caplog.text
        assert ADDRESS not in caplog.text

    async def test_state_does_not_leak_from_one_event_loop_to_the_next(self, monkeypatch):
        # Two loops in one process, as the test suite and a reload both produce. A sender
        # bound to its first loop would refuse the second one's mail; the count is the
        # check, since a task's failure in the background is not logged.
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
        monkeypatch.setenv("EMAIL_FROM", "SheetPredict <jobs@mail.example>")
        keys: list[str] = []

        async def deliver(to, subject, text, *, idempotency_key, headers) -> bool:
            keys.append(idempotency_key)
            return True

        monkeypatch.setattr(email_service, "send", deliver)
        monkeypatch.setattr(job_notifications, "wants_job_emails", AsyncMock(return_value=True))
        monkeypatch.setattr(job_notifications, "_address_of", AsyncMock(return_value=ADDRESS))

        async def burst() -> None:
            for n in range(6):
                job_notifications.send_in_background(_training_mail("someone", f"k{n}"))
            await job_notifications.wait_for_mail()

        await burst()
        await asyncio.to_thread(asyncio.run, burst())

        assert len(keys) == 12

    async def test_a_send_queued_behind_the_cap_that_is_dropped_is_closed(
        self, account, gated_provider
    ):
        # Four wait on the provider behind the closed gate; two more queue behind the
        # cap. A timed drain drops all six, and a queued one must not be left unawaited.
        mails = [_training_mail(account, f"k{n}") for n in range(job_notifications.MAX_SENDS_AT_ONCE + 2)]
        for mail in mails:
            job_notifications.send_in_background(mail)
        await _until(lambda: gated_provider.started == job_notifications.MAX_SENDS_AT_ONCE)

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            assert await job_notifications.wait_for_mail(timeout=0) == len(mails)
            gc.collect()

        # A coroutine that was never started keeps its frame until it is closed.
        assert all(mail.cr_frame is None for mail in mails)
        assert not [w for w in caught if "never awaited" in str(w.message)]

    async def test_a_send_that_refuses_cancellation_cannot_hold_up_the_drain(
        self, monkeypatch
    ):
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
        monkeypatch.setenv("EMAIL_FROM", "SheetPredict <jobs@mail.example>")
        release = asyncio.Event()
        started = 0

        async def stubborn(to, subject, text, *, idempotency_key, headers) -> bool:
            nonlocal started
            started += 1
            try:
                await release.wait()
            except asyncio.CancelledError:
                await release.wait()  # refuses to go until the test lets it
            return True

        monkeypatch.setattr(email_service, "send", stubborn)
        monkeypatch.setattr(job_notifications, "wants_job_emails", AsyncMock(return_value=True))
        monkeypatch.setattr(job_notifications, "_address_of", AsyncMock(return_value=ADDRESS))
        job_notifications.send_in_background(_training_mail("someone", "k"))
        await _until(lambda: started == 1)
        try:
            began = time.monotonic()
            dropped = await asyncio.wait_for(
                job_notifications.wait_for_mail(timeout=0.01), timeout=3
            )
        finally:
            release.set()
            await asyncio.sleep(0)

        assert dropped == 1
        # The grace ran out, the send got its settle time and no more.
        assert time.monotonic() - began < 2.5

    async def test_a_timed_drain_forgets_the_sender_so_a_closed_loop_can_be_collected(
        self, account, gated_provider
    ):
        job_notifications.send_in_background(_training_mail(account, "k"))
        await _until(lambda: gated_provider.started == 1)

        assert await job_notifications.wait_for_mail(timeout=0) == 1
        assert asyncio.get_running_loop() not in job_notifications._senders

    @pytest.mark.parametrize("timeout", [None, 0], ids=["untimed", "timed"])
    async def test_a_drain_that_finds_nothing_in_flight_forgets_the_sender_too(self, timeout):
        # A Semaphore that has been waited on keeps its loop alive, so a sender left
        # registered with nothing left to send pins that loop for the life of the process.
        job_notifications._sender()

        assert await job_notifications.wait_for_mail(timeout=timeout) == 0

        assert asyncio.get_running_loop() not in job_notifications._senders

    async def test_an_untimed_drain_waits_for_mails_handed_off_while_it_waits(
        self, account, gated_provider
    ):
        job_notifications.send_in_background(_training_mail(account, "k1"))
        await _until(lambda: gated_provider.started == 1)

        draining = asyncio.create_task(job_notifications.wait_for_mail())
        await asyncio.sleep(0)  # the drain is now waiting on the first send
        job_notifications.send_in_background(_training_mail(account, "k2"))
        await _until(lambda: gated_provider.started == 2)

        assert not draining.done()  # the latecomer is waited for too
        gated_provider.answer.set()
        assert await draining == 0
        assert gated_provider.sent == ["k1", "k2"]


def _hands_mail_off(tree: ast.AST) -> bool:
    """Any way a module can name the sender's hand-off: the bare name (an import), an
    attribute on any alias of the module, or an import of the name under any alias. A
    name assembled at runtime from strings is past what a convention guard can read."""
    for node in ast.walk(tree):
        named = (isinstance(node, ast.Attribute) and node.attr == "send_in_background") or (
            isinstance(node, ast.Name) and node.id == "send_in_background"
        )
        imported = isinstance(node, ast.ImportFrom) and (node.module or "").endswith(
            "job_notifications"
        ) and any(alias.name == "send_in_background" for alias in node.names)
        if named or imported:
            return True
    return False


def test_the_reaper_is_the_only_caller_of_the_background_sender():
    """The convention stands on this: every other sender of mail awaits inline
    (`apps/backend/CLAUDE.md`, Jobs). A hand-off outside the reaper is a design change,
    made there on purpose — not by a new service finding the function. Read from the
    syntax tree, so an alias of the name or of the module does not slip past it."""
    app = Path(email_service.__file__).resolve().parents[1]
    the_sender_itself = Path(job_notifications.__file__).resolve().relative_to(app)
    callers = [
        str(path.relative_to(app))
        for path in sorted(app.rglob("*.py"))
        if path.relative_to(app) != the_sender_itself
        and _hands_mail_off(ast.parse(path.read_text(encoding="utf-8")))
    ]

    assert callers == ["services/job_reaper.py"]
