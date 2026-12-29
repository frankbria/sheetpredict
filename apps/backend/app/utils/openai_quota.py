"""OpenAI's spending cap: recognise the refusal and alert once per outage.

When the account's monthly cap is spent, OpenAI answers 429 ``insufficient_quota`` until
someone raises the cap. A retry cannot succeed, so the breaker does not retry it, and
every surface serves its rule-based fallback. The refusal is logged at ERROR (which
reaches Sentry) once per outage, not once per call, and counted on every call in
``ai_provider_refusals_total``. The next answer OpenAI gives ends the outage.
"""
import logging
import threading

import openai

logger = logging.getLogger(__name__)

QUOTA_CODE = "insufficient_quota"
ALERT = (
    "OpenAI refused: spending cap reached (insufficient_quota); "
    "AI features are on the rule-based fallback until the cap is raised"
)

_lock = threading.Lock()
_refused = False


def is_quota_refusal(exc: BaseException) -> bool:
    """A 429 whose error code says the account's quota is spent (not a rate limit)."""
    return isinstance(exc, openai.RateLimitError) and exc.code == QUOTA_CODE


def refused() -> bool:
    """Whether OpenAI's last word was a quota refusal (the outage is ongoing)."""
    return _refused


def report_refusal() -> None:
    """Count the refusal; log the ERROR only for the first one of the outage."""
    global _refused
    from app.middleware.metrics import ai_provider_refusals

    ai_provider_refusals.labels(reason=QUOTA_CODE).inc()
    with _lock:
        first, _refused = not _refused, True
    if first:
        logger.error(ALERT)


def answered() -> None:
    """OpenAI answered a call: an outage, if one was on, is over."""
    global _refused
    with _lock:
        was, _refused = _refused, False
    if was:
        logger.info("OpenAI is answering again; AI features are back on the model")


def reset() -> None:
    """Forget any outage (tests)."""
    global _refused
    with _lock:
        _refused = False
