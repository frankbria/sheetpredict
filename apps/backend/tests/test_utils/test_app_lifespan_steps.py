"""The named steps the application lifespan was split into for #694.

The lifespan was one function at cyclomatic complexity 11. Two of its pieces had no
test of their own: the periodic stale-job sweep and closing the rate-limit store.
"""
import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

from app import main
from app.api.routes import production
from app.services import email_service, job_notifications, job_reaper

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture
async def gated_mail(monkeypatch) -> AsyncIterator[SimpleNamespace]:
    """Configured mail whose provider answers nothing until the test opens `answer`.
    No database here: the two reads a send makes are replaced."""
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
    monkeypatch.setenv("EMAIL_FROM", "SheetPredict <jobs@mail.example>")
    gate = SimpleNamespace(answer=asyncio.Event(), sent=[])

    async def deliver(to, subject, text, *, idempotency_key, headers) -> bool:
        await gate.answer.wait()
        gate.sent.append(idempotency_key)
        return True

    monkeypatch.setattr(email_service, "send", deliver)
    monkeypatch.setattr(job_notifications, "wants_job_emails", AsyncMock(return_value=True))
    monkeypatch.setattr(job_notifications, "_address_of", AsyncMock(return_value="a@b.example"))
    yield gate
    gate.answer.set()
    await job_notifications.wait_for_mail()


@pytest.mark.asyncio
async def test_the_periodic_sweep_keeps_going_after_a_failed_iteration(monkeypatch):
    sweeps = AsyncMock(side_effect=[RuntimeError("mongo went away"), None, asyncio.CancelledError()])
    monkeypatch.setattr(job_reaper, "reap_stale_jobs", sweeps)
    monkeypatch.setattr(job_reaper, "JOB_REAPER_INTERVAL_SECONDS", 0)

    with pytest.raises(asyncio.CancelledError):
        await main._reaper_loop()

    assert sweeps.await_count == 3  # the failure did not end the loop


@pytest.mark.asyncio
async def test_a_sweep_that_fails_at_startup_does_not_stop_the_app(monkeypatch):
    monkeypatch.setattr(job_reaper, "reap_stale_jobs", AsyncMock(side_effect=RuntimeError("mongo went away")))

    await main._reap_stale_jobs_once()  # no raise


@pytest.mark.asyncio
async def test_the_rate_limit_store_is_closed_when_it_can_be():
    closable = SimpleNamespace(close=AsyncMock())

    await main._close_rate_limit_store(SimpleNamespace(state=SimpleNamespace(rate_limit_store=closable)))
    await main._close_rate_limit_store(SimpleNamespace(state=SimpleNamespace(rate_limit_store=object())))
    await main._close_rate_limit_store(SimpleNamespace(state=SimpleNamespace()))

    closable.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_stopping_the_sweep_cancels_it_and_tolerates_there_being_none():
    async def forever():
        await asyncio.sleep(3600)

    task = asyncio.create_task(forever())

    await main._stop_reaper(SimpleNamespace(state=SimpleNamespace(reaper_task=task)))
    await main._stop_reaper(SimpleNamespace(state=SimpleNamespace()))

    assert task.cancelled()


# --- Job mail at shutdown (#1205) --------------------------------------------------
#
# The stale-job reaper hands mail to the background sender; shutdown gives it a bounded
# time to finish before the database it reads from closes.


def _mail(key: str):
    return job_notifications.job_finished("someone", "Your training run", job_id="j1", key=key)


@pytest.mark.asyncio
async def test_stopping_the_mail_waits_for_what_is_being_sent(gated_mail):
    job_notifications.send_in_background(_mail("k"))
    stopping = asyncio.create_task(main._stop_job_mail())
    await asyncio.sleep(0.05)

    assert not stopping.done()  # the send is in flight and the grace has not run out

    gated_mail.answer.set()
    await stopping
    assert gated_mail.sent == ["k"]


@pytest.mark.asyncio
async def test_stopping_the_mail_drops_what_outlives_the_grace_and_says_how_many(
    gated_mail, monkeypatch, caplog
):
    monkeypatch.setattr(job_notifications, "MAIL_SHUTDOWN_GRACE_SECONDS", 0.05)
    for n in range(3):
        job_notifications.send_in_background(_mail(f"k{n}"))

    with caplog.at_level(logging.WARNING, logger=main.logger.name):
        await main._stop_job_mail()

    assert "3 notification(s) still in flight at shutdown were dropped" in caplog.text
    assert "a@b.example" not in caplog.text
    assert await job_notifications.wait_for_mail(timeout=0) == 0  # nothing left behind


@pytest.mark.asyncio
async def test_stopping_the_mail_with_nothing_in_flight_says_nothing(caplog):
    with caplog.at_level(logging.WARNING, logger=main.logger.name):
        await main._stop_job_mail()

    assert "dropped" not in caplog.text


@pytest.mark.asyncio
async def test_shutdown_drains_the_mail_before_it_closes_the_database(monkeypatch):
    client = SimpleNamespace(close=MagicMock())
    monkeypatch.setattr(main, "_connect_database", AsyncMock(return_value=client))
    monkeypatch.setattr(main, "initialize_openai_client", lambda: None)
    monkeypatch.setattr(main, "init_cache", AsyncMock())
    monkeypatch.setattr(main, "cleanup_cache", AsyncMock())
    monkeypatch.setattr(main, "_reap_stale_jobs_once", AsyncMock())
    drains: list[tuple[float | None, bool]] = []

    async def spy(timeout=None) -> int:
        drains.append((timeout, client.close.called))
        return 0

    monkeypatch.setattr(job_notifications, "wait_for_mail", spy)

    async with main.lifespan(SimpleNamespace(state=SimpleNamespace())):
        pass

    # Once, for the grace period, and before the database client closed under it.
    assert drains == [(job_notifications.MAIL_SHUTDOWN_GRACE_SECONDS, False)]
    assert client.close.called


@pytest.mark.asyncio
async def test_shutdown_pays_the_usage_writes_before_it_waits_for_the_mail(monkeypatch):
    # A stop the container cuts short may lose mail — the drain has counted and logged
    # it — never the usage writes #279 flushes, so those are paid first.
    steps: list[str] = []
    client = SimpleNamespace(close=MagicMock(side_effect=lambda: steps.append("database closed")))
    monkeypatch.setattr(main, "_connect_database", AsyncMock(return_value=client))
    monkeypatch.setattr(main, "initialize_openai_client", lambda: None)
    monkeypatch.setattr(main, "init_cache", AsyncMock())
    monkeypatch.setattr(main, "cleanup_cache", AsyncMock())
    monkeypatch.setattr(main, "_reap_stale_jobs_once", AsyncMock())

    async def flush() -> None:
        steps.append("usage writes flushed")

    async def spy(timeout=None) -> int:
        steps.append("mail drained")
        return 0

    monkeypatch.setattr(production, "flush_usage_tracking", flush)
    monkeypatch.setattr(job_notifications, "wait_for_mail", spy)

    async with main.lifespan(SimpleNamespace(state=SimpleNamespace())):
        pass

    assert steps == ["usage writes flushed", "mail drained", "database closed"]


@pytest.mark.asyncio
async def test_a_failed_usage_flush_still_drains_the_mail_and_releases_the_rest(monkeypatch):
    steps: list[str] = []
    client = SimpleNamespace(close=MagicMock(side_effect=lambda: steps.append("database closed")))
    cleanup = AsyncMock(side_effect=lambda: steps.append("cache closed"))
    monkeypatch.setattr(main, "_connect_database", AsyncMock(return_value=client))
    monkeypatch.setattr(main, "initialize_openai_client", lambda: None)
    monkeypatch.setattr(main, "init_cache", AsyncMock())
    monkeypatch.setattr(main, "cleanup_cache", cleanup)
    monkeypatch.setattr(main, "_reap_stale_jobs_once", AsyncMock())

    async def failing_flush() -> None:
        steps.append("usage flush failed")
        raise RuntimeError("boom")

    async def spy(timeout=None) -> int:
        steps.append("mail drained")
        return 0

    monkeypatch.setattr(production, "flush_usage_tracking", failing_flush)
    monkeypatch.setattr(job_notifications, "wait_for_mail", spy)

    with pytest.raises(RuntimeError, match="boom"):
        async with main.lifespan(SimpleNamespace(state=SimpleNamespace())):
            pass

    # The step that failed is reported; the mail still got its counted, bounded drop, and
    # nothing the app holds was left open behind that failure.
    assert steps == ["usage flush failed", "mail drained", "database closed", "cache closed"]


@pytest.fixture
def releasing(monkeypatch) -> SimpleNamespace:
    """The lifespan's seams, recording the order its shutdown steps run in."""
    steps: list[str] = []
    client = SimpleNamespace(close=MagicMock(side_effect=lambda: steps.append("database closed")))
    store = SimpleNamespace(close=AsyncMock(side_effect=lambda: steps.append("rate-limit store closed")))
    flush, cleanup = AsyncMock(), AsyncMock()
    monkeypatch.setattr(main, "_connect_database", AsyncMock(return_value=client))
    monkeypatch.setattr(main, "initialize_openai_client", lambda: None)
    monkeypatch.setattr(main, "init_cache", AsyncMock())
    monkeypatch.setattr(main, "build_rate_limit_store", lambda url: store)
    monkeypatch.setattr(main, "_reap_stale_jobs_once", AsyncMock())
    monkeypatch.setattr(main, "cleanup_cache", cleanup)
    monkeypatch.setattr(production, "flush_usage_tracking", flush)

    async def spy(timeout=None) -> int:
        steps.append("mail drained")
        return 0

    monkeypatch.setattr(job_notifications, "wait_for_mail", spy)
    return SimpleNamespace(steps=steps, flush=flush, cleanup=cleanup)


@pytest.mark.asyncio
async def test_a_release_that_fails_does_not_stop_the_ones_after_it(releasing):
    releasing.cleanup.side_effect = RuntimeError("redis is away")

    with pytest.raises(RuntimeError, match="redis is away"):
        async with main.lifespan(SimpleNamespace(state=SimpleNamespace())):
            pass

    # The drain and the database's close ran before it; the rate-limit store's after it.
    assert releasing.steps == ["mail drained", "database closed", "rate-limit store closed"]


@pytest.mark.asyncio
async def test_no_failure_is_lost_when_a_release_fails_too(releasing):
    releasing.flush.side_effect = RuntimeError("boom")
    releasing.cleanup.side_effect = RuntimeError("redis is away")

    with pytest.raises(RuntimeError, match="boom") as raised:
        async with main.lifespan(SimpleNamespace(state=SimpleNamespace())):
            pass

    # Every release ran; the flush's failure is the one raised, with the later one noted.
    assert releasing.steps == ["mail drained", "database closed", "rate-limit store closed"]
    assert raised.value.__notes__ == ["also failed during shutdown: RuntimeError"]


@pytest.mark.asyncio
async def test_a_cancellation_ends_the_shutdown_at_once(releasing, monkeypatch):
    # A cancellation is the caller saying stop now: the steps after it do not run, and it
    # is not swallowed. (uvicorn never cancels a lifespan shutdown — a second signal exits
    # the process — so this is here to state the rule, not to describe a deploy.)
    async def cancelled_drain() -> None:
        asyncio.current_task().cancel()
        await asyncio.sleep(0)  # the cancellation lands here

    monkeypatch.setattr(main, "_stop_job_mail", cancelled_drain)

    with pytest.raises(asyncio.CancelledError):
        async with main.lifespan(SimpleNamespace(state=SimpleNamespace())):
            pass

    assert releasing.steps == []  # nothing after the drain ran


@pytest.mark.asyncio
async def test_shutdown_stops_the_reaper_before_any_other_step(releasing, monkeypatch):
    # The reaper is the one thing that hands mail off. Stopped first, nothing is handed
    # off after the drain, so nothing is left for the database close to cut off.
    real_stop = main._stop_reaper

    async def stopped(app) -> None:
        await real_stop(app)  # the periodic task is cancelled here, as in a real shutdown
        releasing.steps.append("reaper stopped")

    monkeypatch.setattr(main, "_stop_reaper", stopped)
    releasing.flush.side_effect = lambda: releasing.steps.append("usage flushed")
    releasing.cleanup.side_effect = lambda: releasing.steps.append("cache closed")

    async with main.lifespan(SimpleNamespace(state=SimpleNamespace())):
        pass

    assert releasing.steps == [
        "reaper stopped",
        "usage flushed",
        "mail drained",
        "database closed",
        "cache closed",
        "rate-limit store closed",
    ]


def test_the_container_gives_the_shutdown_enough_time():
    """On SIGTERM a worker first drains in-flight requests, then the lifespan waits up to
    MAIL_SHUTDOWN_GRACE_SECONDS + CANCEL_SETTLE_SECONDS for job mail (#1205). Compose's
    default stop grace is 10 s, which a request drain plus that wait can outrun: the
    SIGKILL then loses the mail without the count the drain logs. The backend's
    `stop_grace_period` must cover both — gunicorn's own graceful timeout (30 s, its
    default) is the number to stay at or above."""
    compose = yaml.safe_load((REPO_ROOT / "docker-compose.deploy.yml").read_text())
    grace = compose["services"]["backend"]["stop_grace_period"]

    seconds = float(str(grace).rstrip("s"))
    needed = job_notifications.MAIL_SHUTDOWN_GRACE_SECONDS + job_notifications.CANCEL_SETTLE_SECONDS
    assert needed == 6.0  # the 5 s grace and 1 s settle this file's and the ADR's arithmetic name
    assert seconds >= 30, (grace, needed)
