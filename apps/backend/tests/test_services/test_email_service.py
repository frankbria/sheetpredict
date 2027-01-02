"""#494 AC1, AC4: mail goes out through Resend's HTTP API, and only when configured.

The transport is the seam: every test hands the service an `httpx.MockTransport`, so the
request that would reach api.resend.com is the thing asserted on.
"""

import asyncio
import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.services import email_service


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
    monkeypatch.setenv("EMAIL_FROM", "SheetPredict <jobs@mail.example>")


def _resend(monkeypatch, handler) -> list[httpx.Request]:
    """Route the service's client to `handler` and collect what it was sent."""
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(
        email_service,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(record)),
    )
    return seen


def _accepted(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"id": "email_1"})


# Resend's documented answer to a key reused with different content
# (https://resend.com/docs/dashboard/emails/idempotency-keys).
_KEY_REUSED = {
    "statusCode": 409,
    "name": "invalid_idempotent_request",
    "message": "Same idempotency key used with a different request payload.",
}
# Resend's documented answer to a key whose first request is still in flight
# (https://resend.com/docs/api-reference/errors): safe to ask again under the same key.
_KEY_IN_FLIGHT = {"statusCode": 409, "name": "concurrent_idempotent_requests"}
_RATE_LIMITED = {"statusCode": 429, "name": "rate_limit_exceeded"}


class _Sleeps:
    """What `send` waited between attempts, in order (#1205)."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


@pytest.fixture(autouse=True)
def no_wait_between_attempts(monkeypatch) -> _Sleeps:
    """A retried send waits between attempts; the suite records the waits instead."""
    sleeps = _Sleeps()
    monkeypatch.setattr(email_service, "_sleep", sleeps)
    return sleeps


class TestConfiguration:
    def test_no_key_means_not_configured(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "")
        monkeypatch.setenv("EMAIL_FROM", "jobs@mail.example")

        assert email_service.is_configured() is False
        assert "RESEND_API_KEY" in (email_service.configuration_warning() or "")

    def test_a_key_without_a_sender_is_not_configured(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "re_test_key")
        monkeypatch.setenv("EMAIL_FROM", "   ")

        assert email_service.is_configured() is False
        assert "EMAIL_FROM" in (email_service.configuration_warning() or "")

    def test_key_and_sender_are_configured(self, configured):
        assert email_service.is_configured() is True
        assert email_service.configuration_warning() is None


class TestSend:
    async def test_an_unconfigured_send_makes_no_request(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "")
        seen = _resend(monkeypatch, _accepted)

        sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert seen == []

    async def test_a_send_posts_the_message_to_resend(self, configured, monkeypatch):
        seen = _resend(monkeypatch, _accepted)

        sent = await email_service.send(
            "a@b.example", "Hello", "Body", idempotency_key="training-m1-completed"
        )

        assert sent is True
        (request,) = seen
        assert str(request.url) == "https://api.resend.com/emails"
        assert request.headers["authorization"] == "Bearer re_test_key"
        assert request.headers["idempotency-key"] == "training-m1-completed"
        assert json.loads(request.content) == {
            "from": "SheetPredict <jobs@mail.example>",
            "to": ["a@b.example"],
            "subject": "Hello",
            "text": "Body\n\nNoatak Enterprises, LLC\n2501 W Happy Valley Rd Suite 4\n#1054\n"
            "Phoenix, AZ 85085\nUnited States\n",
        }

    async def test_headers_go_out_with_the_message(self, configured, monkeypatch):
        seen = _resend(monkeypatch, _accepted)
        headers = {"List-Unsubscribe": "<https://app.example/u?token=t>"}

        await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k", headers=headers)

        (request,) = seen
        assert json.loads(request.content)["headers"] == headers

    async def test_a_padded_key_is_sent_without_its_padding(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", " re_test_key\n")
        monkeypatch.setenv("EMAIL_FROM", "jobs@mail.example")
        seen = _resend(monkeypatch, _accepted)

        await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert seen[0].headers["authorization"] == "Bearer re_test_key"

    async def test_a_refusal_is_false_not_an_exception(self, configured, monkeypatch, caplog):
        _resend(monkeypatch, lambda _: httpx.Response(422, json={"message": "bad a@b.example"}))

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert "HTTPStatusError" in caplog.text

    async def test_a_refused_reuse_of_a_key_is_a_duplicate_not_a_lost_mail(
        self, configured, monkeypatch, caplog
    ):
        # #1204: the task and the reaper report one failure in different words under one
        # key. Resend refuses the second; the first is the mail the owner got.
        _resend(monkeypatch, lambda _: httpx.Response(409, json=_KEY_REUSED))

        with caplog.at_level(logging.INFO, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is True
        # Only this service's lines: httpx logs each request itself once the app has
        # configured logging, which depends on what ran earlier in the session.
        own = [record for record in caplog.records if record.name == email_service.logger.name]
        assert [record.levelname for record in own] == ["INFO"]
        assert "not sent" not in caplog.text
        assert "already used" in caplog.text
        assert "a@b.example" not in caplog.text

    @pytest.mark.parametrize(
        "refusal",
        [
            httpx.Response(422, json={"statusCode": 422, "name": "invalid_idempotent_request"}),
            httpx.Response(409, text="<html>conflict</html>"),
            httpx.Response(409, json=["invalid_idempotent_request"]),
        ],
        ids=["another-status", "not-json", "not-an-object"],
    )
    async def test_any_other_refusal_is_still_a_mail_that_was_not_sent(
        self, configured, monkeypatch, caplog, refusal
    ):
        _resend(monkeypatch, lambda _: refusal)

        with caplog.at_level(logging.INFO, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert "Email not sent: HTTPStatusError" in caplog.text

    async def test_an_unreachable_provider_is_false_not_an_exception(self, configured, monkeypatch):
        def unreachable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        _resend(monkeypatch, unreachable)

        assert await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k") is False

    async def test_a_failure_logs_neither_the_address_nor_the_key(
        self, configured, monkeypatch, caplog
    ):
        _resend(monkeypatch, lambda _: httpx.Response(500, text="boom a@b.example"))

        with caplog.at_level(logging.DEBUG, logger=email_service.logger.name):
            await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert "a@b.example" not in caplog.text
        assert "re_test_key" not in caplog.text


def _then(*outcomes):
    """A provider that answers with each outcome in turn and keeps the last one. An
    outcome is a response, a handler, or an Exception raised as a transport error."""
    remaining = list(outcomes)

    def answer(request: httpx.Request) -> httpx.Response:
        outcome = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome(request) if callable(outcome) else outcome

    return answer


class TestARetry:
    """#1205: a send the provider did not take is asked again, under the same key."""

    async def test_a_transport_error_is_retried_under_the_same_key(
        self, configured, monkeypatch, no_wait_between_attempts
    ):
        calls = 0

        def answer(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.ConnectError("no route", request=request)
            return _accepted(request)

        seen = _resend(monkeypatch, answer)

        sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is True
        assert [request.headers["idempotency-key"] for request in seen] == ["k", "k"]
        assert no_wait_between_attempts.waits == [email_service.RETRY_DELAYS_SECONDS[0]]

    async def test_a_server_error_whose_body_cannot_be_read_is_asked_again(
        self, configured, monkeypatch, no_wait_between_attempts
    ):
        # A 5xx whose body is not the encoding it claims. The answer could not be read,
        # which is a failure to read it, not a refusal — `DecodingError` is not a
        # `TransportError`, so it is named here. (Built as the request is answered: the
        # body is decoded as it arrives.)
        def unreadable(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, content=b"not gzip", headers={"Content-Encoding": "gzip"})

        seen = _resend(monkeypatch, _then(unreadable, _accepted))

        sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is True
        assert [request.headers["idempotency-key"] for request in seen] == ["k", "k"]
        assert no_wait_between_attempts.waits == [email_service.RETRY_DELAYS_SECONDS[0]]

    @pytest.mark.parametrize(
        "busy",
        [
            httpx.Response(500, text="boom"),
            httpx.Response(429, json={**_RATE_LIMITED, "message": "Too many requests"}),
            httpx.Response(
                409, json={**_KEY_IN_FLIGHT, "message": "A request with this key is in flight"}
            ),
        ],
        ids=["server-error", "rate-limited", "key-in-flight"],
    )
    async def test_a_busy_provider_is_asked_again(
        self, configured, monkeypatch, no_wait_between_attempts, busy
    ):
        seen = _resend(monkeypatch, _then(busy, _accepted))

        sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is True
        assert len(seen) == 2
        assert no_wait_between_attempts.waits == [email_service.RETRY_DELAYS_SECONDS[0]]

    async def test_a_key_still_in_flight_ends_as_the_duplicate_it_became(
        self, configured, monkeypatch, caplog
    ):
        # The comment on #1205: asked again, the key has either delivered (the original
        # answer) or is refused as a reuse; both mean the owner was mailed.
        _resend(monkeypatch, _then(httpx.Response(409, json=_KEY_IN_FLIGHT), httpx.Response(409, json=_KEY_REUSED)))

        with caplog.at_level(logging.INFO, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is True
        assert [r.levelname for r in caplog.records if r.name == email_service.logger.name] == ["INFO"]
        assert "not sent" not in caplog.text

    async def test_three_attempts_are_the_limit(
        self, configured, monkeypatch, caplog, no_wait_between_attempts
    ):
        def unreachable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        seen = _resend(monkeypatch, unreachable)

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert len(seen) == email_service.MAX_ATTEMPTS == 3
        assert no_wait_between_attempts.waits == list(email_service.RETRY_DELAYS_SECONDS) == [1, 2]
        assert caplog.text.count("Email not sent: ConnectError") == 1

    @pytest.mark.parametrize(
        "refusal",
        [
            httpx.Response(422, json={"statusCode": 422, "name": "validation_error"}),
            httpx.Response(401, json={"statusCode": 401, "name": "missing_api_key"}),
            httpx.Response(403, json={"statusCode": 403, "name": "suspended_api_key"}),
            httpx.Response(404, json={"statusCode": 404, "name": "not_found"}),
            httpx.Response(400, json={"statusCode": 400, "name": "invalid_idempotency_key"}),
            httpx.Response(429, json={"statusCode": 429, "name": "daily_quota_exceeded"}),
            httpx.Response(429, json={"statusCode": 429, "name": "monthly_quota_exceeded"}),
            httpx.Response(409, json={"statusCode": 409, "name": "something_else"}),
            httpx.Response(429, text="<html>busy</html>"),
            httpx.Response(409, text="<html>busy</html>"),
            httpx.Response(600, text="a proxy's own misconfiguration"),
        ],
        ids=[
            "validation", "no-key", "suspended", "not-found", "bad-key",
            "daily-quota", "monthly-quota", "unknown-409", "429-not-json", "409-not-json",
            "above-5xx",
        ],
    )
    async def test_anything_else_is_not_retried(
        self, configured, monkeypatch, caplog, no_wait_between_attempts, refusal
    ):
        seen = _resend(monkeypatch, _then(refusal))

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert len(seen) == 1
        assert no_wait_between_attempts.waits == []
        assert "Email not sent: HTTPStatusError" in caplog.text

    async def test_an_attempt_is_cut_off_at_its_deadline_while_bytes_keep_arriving(
        self, configured, monkeypatch, no_wait_between_attempts
    ):
        # httpx's timeout bounds an idle connection, not a response that keeps arriving;
        # the deadline bounds the whole attempt, which is what makes ADR-004's
        # "3 × 10 s" per mail true.
        server = _trickling_provider(seconds=1.5)
        assert email_service.HTTP_TIMEOUT_SECONDS == 10.0  # the deadline the ADR names
        monkeypatch.setattr(
            email_service, "RESEND_EMAILS_URL", f"http://127.0.0.1:{server.server_port}/emails"
        )
        monkeypatch.setattr(email_service, "HTTP_TIMEOUT_SECONDS", 0.2)
        began = time.monotonic()
        try:
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")
        finally:
            server.shutdown()
            server.server_close()  # shutdown() stops the loop; the listening socket is this one's to close
        assert sent is False
        # three cut-off attempts, about 0.6 s; one full trickle is 1.5 s, three of them 4.5 s
        assert time.monotonic() - began < 2.5
        assert no_wait_between_attempts.waits == list(email_service.RETRY_DELAYS_SECONDS)

    async def test_without_an_attempt_the_mail_is_reported_not_sent_with_the_reason(
        self, configured, monkeypatch, caplog
    ):
        monkeypatch.setattr(email_service, "MAX_ATTEMPTS", 0)

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert "Email not sent: no attempt was made" in caplog.text

    async def test_a_key_busy_through_every_attempt_is_logged_by_its_status_alone(
        self, configured, monkeypatch, caplog
    ):
        # Asked again, the key has either delivered or is a reuse (ADR-004 section 3), so
        # the status says what happened; the log rule allows nothing more.
        seen = _resend(monkeypatch, _then(httpx.Response(409, json=_KEY_IN_FLIGHT)))

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert len(seen) == email_service.MAX_ATTEMPTS
        assert "Email not sent: HTTPStatusError (409)" in caplog.text
        assert "still in flight" not in caplog.text
        assert "concurrent_idempotent_requests" not in caplog.text  # the status, not the body's word

    @pytest.mark.parametrize(
        ("answer", "logged"),
        [
            (httpx.Response(503, text="unavailable"), "HTTPStatusError (503)"),
            (
                httpx.Response(429, json={**_RATE_LIMITED, "message": "Too many requests"}),
                "HTTPStatusError (429)",
            ),
        ],
        ids=["server-error", "rate-limited"],
    )
    async def test_a_status_that_ran_out_of_attempts_is_logged_with_its_number(
        self, configured, monkeypatch, caplog, answer, logged
    ):
        _resend(monkeypatch, _then(answer))

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        # The status alone reaches the log: not one word of the body's, even a known one.
        assert f"Email not sent: {logged}" in caplog.text
        assert "rate_limit_exceeded" not in caplog.text

    async def test_a_name_the_provider_made_up_is_not_written_to_the_log(
        self, configured, monkeypatch, caplog
    ):
        # The log rule: the class or the status, never a body's text. `name` is the
        # body's, so only this module's own vocabulary for it reaches the log.
        forged = "someone@customer.example\nWARNING forged line"
        _resend(monkeypatch, _then(httpx.Response(503, json={"name": forged})))

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert "Email not sent: HTTPStatusError (503)" in caplog.text
        assert "customer.example" not in caplog.text
        assert "forged" not in caplog.text

    async def test_a_cancellation_during_a_wait_between_attempts_is_not_swallowed(
        self, configured, monkeypatch
    ):
        # The shutdown drain cancels a send mid-retry and bounds shutdown by it, so a
        # cancellation must pass through `send`: it logs an Exception, and this is not one.
        _resend(monkeypatch, _then(httpx.Response(503, text="unavailable")))
        waiting = asyncio.Event()

        async def hold(seconds: float) -> None:
            waiting.set()
            await asyncio.sleep(30)

        monkeypatch.setattr(email_service, "_sleep", hold)
        sending = asyncio.create_task(
            email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")
        )
        await asyncio.wait_for(waiting.wait(), timeout=5)

        sending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await sending

    @pytest.mark.parametrize(
        ("status", "requests", "logged"),
        [(503, 3, "Email not sent: HTTPStatusError (503)"), (429, 1, "Email not sent: HTTPStatusError")],
        ids=["server-error", "rate-limited"],
    )
    async def test_a_name_that_is_not_a_word_names_nothing_and_breaks_nothing(
        self, configured, monkeypatch, caplog, no_wait_between_attempts, status, requests, logged
    ):
        # A body like {"name": ["unavailable"]}: not a word, so it names nothing. A 5xx is
        # worth asking again on its status alone; a 429 only by name, so this one is final.
        seen = _resend(monkeypatch, _then(httpx.Response(status, json={"name": ["unavailable"]})))

        with caplog.at_level(logging.WARNING, logger=email_service.logger.name):
            sent = await email_service.send("a@b.example", "Hello", "Body", idempotency_key="k")

        assert sent is False
        assert len(seen) == requests
        assert logged in caplog.text
        assert "TypeError" not in caplog.text


def _trickling_provider(seconds: float) -> ThreadingHTTPServer:
    """A local provider that answers with the status line at once, then one byte every
    50 ms for `seconds`: never idle long enough for a per-read timeout."""
    class Trickling(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server's name
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "100")
            self.end_headers()
            try:
                for _ in range(int(seconds / 0.05)):
                    self.wfile.write(b" ")
                    self.wfile.flush()
                    time.sleep(0.05)
            except OSError:  # the attempt was cut off and its connection closed
                return

        def log_message(self, format: str, *args: object) -> None:  # quiet
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Trickling)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_the_email_address_lines_are_the_legal_pages_lines():
    """Emails and the legal pages show one business address (CAN-SPAM needs it in mail)."""
    import re
    from pathlib import Path

    company = Path(__file__).resolve().parents[3] / "frontend" / "lib" / "legal" / "company.ts"
    block = re.search(r"postalAddress: \[(.*?)\]", company.read_text(), re.S)
    assert block is not None, "COMPANY.postalAddress is missing from company.ts"
    assert tuple(re.findall(r"'([^']*)'", block.group(1))) == email_service.POSTAL_ADDRESS


def test_every_message_ends_with_the_postal_address():
    text = email_service.with_postal_address("Training finished.\n")
    assert text.startswith("Training finished.\n\n")
    assert text.endswith("\n".join(email_service.POSTAL_ADDRESS) + "\n")
