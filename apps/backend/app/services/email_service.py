"""Transactional email through Resend's HTTP API (#494, ADR-004).

Sending is optional. With `RESEND_API_KEY` or `EMAIL_FROM` unset the app runs as it did
before and `send` does nothing, which is what keeps a secret-less build and the test suite
from needing a provider. Both are read on every call (blank means unset, as compose passes
`${RESEND_API_KEY:-}`), so importing this module touches no configuration.

`send` never raises: a notification is never worth failing the work it reports on.

Every message ends with the company's postal address (CAN-SPAM), the same lines the
legal pages show (`apps/frontend/lib/legal/company.ts::COMPANY.postalAddress`).
"""

import asyncio
import logging
import os
from collections.abc import Mapping

import httpx

logger = logging.getLogger(__name__)

RESEND_EMAILS_URL = "https://api.resend.com/emails"
#: The business address every message ends with; the legal pages show the same lines.
POSTAL_ADDRESS = (
    "Noatak Enterprises, LLC",
    "2501 W Happy Valley Rd Suite 4",
    "#1054",
    "Phoenix, AZ 85085",
    "United States",
)
_SETTINGS = ("RESEND_API_KEY", "EMAIL_FROM")
# https://resend.com/docs/dashboard/emails/idempotency-keys
_KEY_ALREADY_USED = "invalid_idempotent_request"
#: Attempts for a send the provider did not take, and the waits between them (#1205).
MAX_ATTEMPTS = 3
RETRY_DELAYS_SECONDS = (1.0, 2.0)
if len(RETRY_DELAYS_SECONDS) != MAX_ATTEMPTS - 1 or MAX_ATTEMPTS < 2:  # not an assert: -O keeps it
    raise RuntimeError("email_service: one wait is needed between each pair of attempts")
# https://resend.com/docs/api-reference/errors: one status carries several meanings, so
# the body's name decides. The per-second limit is worth asking again; the quota
# refusals that share its status are not.
_RETRYABLE_429 = frozenset({"rate_limit_exceeded"})
# A key whose first request is still in flight: asked again, it is either the original
# answer or the duplicate refusal, both of which mean the owner was mailed.
_RETRYABLE_409 = frozenset({"concurrent_idempotent_requests"})
# The seam the suite replaces so no test waits between attempts.
_sleep = asyncio.sleep


def _setting(name: str) -> str:
    return os.getenv(name, "").strip()


def configuration_warning() -> str | None:
    """Why no mail will be sent, or None when it will."""
    missing = [name for name in _SETTINGS if not _setting(name)]
    if not missing:
        return None
    return f"not sending mail ({' and '.join(missing)} unset)"


def is_configured() -> bool:
    return configuration_warning() is None


HTTP_TIMEOUT_SECONDS = 10.0  # what one attempt may take in all; see `_attempt`


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS)


def _refusal_name(response: httpx.Response) -> str | None:
    """The `name` of a JSON error body as Resend documents it; None without one — or with
    one that is not a word, which names nothing and must not break the asking."""
    try:
        body = response.json()
    except ValueError:
        return None
    name = body.get("name") if isinstance(body, dict) else None
    return name if isinstance(name, str) else None


def _key_was_already_used(response: httpx.Response) -> bool:
    """Resend's refusal of a key that an earlier request, worded differently, used."""
    return response.status_code == httpx.codes.CONFLICT and _refusal_name(response) == _KEY_ALREADY_USED


def _is_retryable(response: httpx.Response) -> bool:
    """The answers worth asking again under the same key: a server error, the per-second
    rate limit, and a key whose first request is still in flight. The quota refusals
    share 429 and are final, as is a body this service does not know."""
    if response.status_code // 100 == 5:  # 5xx, and nothing a misconfigured proxy invents above
        return True
    if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
        return _refusal_name(response) in _RETRYABLE_429
    return response.status_code == httpx.codes.CONFLICT and _refusal_name(response) in _RETRYABLE_409


def with_postal_address(text: str) -> str:
    """The message with the company's postal address after it."""
    return f"{text.rstrip()}\n\n" + "\n".join(POSTAL_ADDRESS) + "\n"


def _payload(
    to: str, subject: str, text: str, headers: Mapping[str, str] | None
) -> dict[str, object]:
    message: dict[str, object] = {
        "from": _setting("EMAIL_FROM"),
        "to": [to],
        "subject": subject,
        "text": with_postal_address(text),
    }
    if headers:
        message["headers"] = dict(headers)
    return message


class _Retryable(Exception):
    """An answer worth another attempt; `log_name` is what the failure is logged as
    once the attempts run out."""

    def __init__(self, log_name: str) -> None:
        super().__init__(log_name)
        self.log_name = log_name


async def _attempt(
    to: str, subject: str, text: str, *, idempotency_key: str, headers: Mapping[str, str] | None
) -> httpx.Response:
    """One POST to Resend, within `HTTP_TIMEOUT_SECONDS` in all. The payload is built
    from the call's arguments each time, so every attempt under a key carries the same
    bytes."""
    try:
        async with asyncio.timeout(HTTP_TIMEOUT_SECONDS), _client() as client:
            return await client.post(
                RESEND_EMAILS_URL,
                headers={
                    "Authorization": f"Bearer {_setting('RESEND_API_KEY')}",
                    "Idempotency-Key": idempotency_key,
                },
                json=_payload(to, subject, text, headers),
            )
    except TimeoutError as exc:
        # The deadline, which httpx's own timeout is not: that one bounds an idle
        # connection, not a response that keeps arriving.
        raise _Retryable("TimeoutError") from exc


async def _ask(
    to: str, subject: str, text: str, *, idempotency_key: str, headers: Mapping[str, str] | None
) -> bool:
    """One attempt. True when the provider took the message, or had already taken one
    under this key; raises `_Retryable` when another attempt is allowed. Any other
    refusal propagates as the exception the caller logs."""
    try:
        response = await _attempt(
            to, subject, text, idempotency_key=idempotency_key, headers=headers
        )
    except (httpx.TransportError, httpx.DecodingError) as exc:
        # Whether the request reached the provider is not known (a ReadTimeout sent it);
        # the same key is what makes asking again safe. A body that cannot be decoded is
        # an answer this service could not read — not a refusal, so not final.
        raise _Retryable(type(exc).__name__) from exc
    if _key_was_already_used(response):
        logger.info("Email not repeated: its idempotency key was already used")
        return True
    if _is_retryable(response):
        # what raise_for_status would have raised. An exhausted 409 means the key was
        # still in flight: the first request may yet deliver (ADR-004 section 3).
        raise _Retryable(f"HTTPStatusError ({response.status_code})")
    response.raise_for_status()
    return True


async def _send_with_retries(
    to: str, subject: str, text: str, *, idempotency_key: str, headers: Mapping[str, str] | None
) -> bool:
    """The attempts and their waits. Any refusal that is not worth another attempt
    propagates, as the exception the caller logs."""
    failure = "no attempt was made"  # MAX_ATTEMPTS < 1 is a misconfiguration, said not hidden
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return await _ask(to, subject, text, idempotency_key=idempotency_key, headers=headers)
        except _Retryable as retry:
            if attempt == MAX_ATTEMPTS:
                failure = retry.log_name
                break
            await _sleep(RETRY_DELAYS_SECONDS[attempt - 1])
    logger.warning("Email not sent: %s", failure)
    return False


async def send(
    to: str,
    subject: str,
    text: str,
    *,
    idempotency_key: str,
    headers: Mapping[str, str] | None = None,
) -> bool:
    """Send one plain-text message, with any extra `headers` (e.g. `List-Unsubscribe`);
    True when Resend took it, or had already taken one under this `idempotency_key`.

    Resend delivers one message per key (a repeat is answered without sending, or
    refused if its content differs), so two paths that both see a job end (its own task
    and the stale-job reaper) mail once. The refusal is that design working, not a lost
    mail, and is logged as such (#1204).

    A send the provider did not take is asked again, under the same key, up to
    MAX_ATTEMPTS times (#1205): for a transport error, a 5xx, a 429 `rate_limit_exceeded`
    and a 409 `concurrent_idempotent_requests`. That is safe for the same reason the
    duplicate above is; it covers an outage of a few seconds and nothing longer (ADR-004).
    """
    if not is_configured():
        return False
    try:
        return await _send_with_retries(
            to, subject, text, idempotency_key=idempotency_key, headers=headers
        )
    except Exception as exc:  # noqa: BLE001 - a failed notification must never raise
        # The class only: the message of an HTTP error quotes the response, which can
        # quote the recipient, and WARNING lines are kept.
        logger.warning("Email not sent: %s", type(exc).__name__)
        return False
