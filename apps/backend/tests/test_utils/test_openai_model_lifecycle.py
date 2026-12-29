"""#1295: the default model must be one OpenAI still serves, called the way it takes it.

gpt-4o-mini, the default until #1295, shuts down on 2027-01-14, and the gpt-6 models
that replace it are reasoning models: they refuse ``max_tokens`` and take
``temperature`` only with ``reasoning_effort="none"`` (checked against the live API on
2026-12-28). ``create_completion`` builds that shape for every call site and retries
once on the fallback model when the configured one is gone.
"""

import httpx
import pytest
from openai import BadRequestError, NotFoundError

from app.utils import openai_client
from app.utils.openai_client import (
    DEFAULT_OPENAI_FALLBACK_MODEL,
    DEFAULT_OPENAI_MODEL,
    SUPPORTED_DEFAULT_MODELS,
    answered_by,
    create_completion,
    openai_fallback_model,
)

pytestmark = pytest.mark.unit

#: Models OpenAI has shut down or scheduled for shutdown that this code once used or
#: might drift back to. Every entry shuts down on or before 2027-01-14
#: (platform.openai.com/docs/deprecations, read 2026-12-28).
RETIRED = {"gpt-4o-mini", "gpt-4o", "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "gpt-4", "gpt-4-turbo"}


@pytest.fixture(autouse=True)
def _forget_gone_models():
    """`_GONE_MODELS` is per-process state; each test starts with none."""
    openai_client._GONE_MODELS.clear()
    yield
    openai_client._GONE_MODELS.clear()


def _api_error(cls, status: int, code: str):
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    response = httpx.Response(status, request=request, json={"error": {"code": code}})
    return cls(code, response=response, body={"code": code})


class _Create:
    """A stand-in for a client's bound ``chat.completions.create``: records each call
    and raises the queued error for a model, if any."""

    def __init__(self, errors: dict[str, Exception] | None = None):
        self.calls: list[dict] = []
        self.errors = errors or {}

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs["model"] in self.errors:
            raise self.errors[kwargs["model"]]
        return {"answered_by": kwargs["model"]}


def test_the_defaults_are_supported_and_not_retired():
    assert {DEFAULT_OPENAI_MODEL, DEFAULT_OPENAI_FALLBACK_MODEL} <= SUPPORTED_DEFAULT_MODELS
    assert not SUPPORTED_DEFAULT_MODELS & RETIRED
    assert DEFAULT_OPENAI_FALLBACK_MODEL != DEFAULT_OPENAI_MODEL


def test_the_call_takes_the_reasoning_model_shape():
    create = _Create()

    create_completion(
        create, model="gpt-6-luna", messages=[], temperature=0.4, max_output_tokens=600,
        response_format={"type": "json_object"},
    )

    (call,) = create.calls
    assert call == {
        "model": "gpt-6-luna",
        "messages": [],
        "temperature": 0.4,
        "max_completion_tokens": 600,
        "reasoning_effort": "none",
        "response_format": {"type": "json_object"},
    }
    assert "max_tokens" not in call


@pytest.mark.parametrize("model", ["gpt-4o-mini", "gpt-5", "o3", "o4-mini", "gpt-5-chat-latest"])
def test_a_model_outside_the_verified_family_is_sent_no_reasoning_parameter(model):
    """Older gpt-5 and o-series models refuse reasoning_effort="none"; pre-reasoning
    models refuse the parameter. Only gpt-6 was verified to take it (#1295 review)."""
    create = _Create()

    create_completion(create, model=model, messages=[], temperature=0.4, max_output_tokens=600)

    (call,) = create.calls
    assert "reasoning_effort" not in call
    assert call["max_completion_tokens"] == 600
    assert call["temperature"] == 0.4


def test_the_fallback_gets_the_parameters_it_takes(monkeypatch):
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "gpt-6.1-terra")
    create = _Create({"gpt-4.1": _api_error(NotFoundError, 404, "model_not_found")})

    create_completion(create, model="gpt-4.1", messages=[], temperature=0.7, max_output_tokens=10)

    first, retry = create.calls
    assert "reasoning_effort" not in first
    assert retry["model"] == "gpt-6.1-terra" and retry["reasoning_effort"] == "none"


def test_a_404_that_is_not_a_missing_model_is_not_retried():
    create = _Create({"m": _api_error(NotFoundError, 404, "not_found")})

    with pytest.raises(NotFoundError):
        create_completion(create, model="m", messages=[], temperature=0.7, max_output_tokens=10)

    assert len(create.calls) == 1


def test_answered_by_names_the_model_that_answered():
    class _Response:
        model = "gpt-6.1-terra"

    assert answered_by(_Response(), "gpt-6-luna") == "gpt-6.1-terra"
    assert answered_by(object(), "gpt-6-luna") == "gpt-6-luna"
    assert answered_by({"answered_by": "x"}, "gpt-6-luna") == "gpt-6-luna"


def test_a_missing_model_is_retried_once_on_the_fallback(monkeypatch, caplog):
    monkeypatch.delenv("OPENAI_FALLBACK_MODEL", raising=False)
    create = _Create({"retired": _api_error(NotFoundError, 404, "model_not_found")})

    result = create_completion(create, model="retired", messages=[], temperature=0.7, max_output_tokens=10)

    assert result == {"answered_by": DEFAULT_OPENAI_FALLBACK_MODEL}
    assert [c["model"] for c in create.calls] == ["retired", DEFAULT_OPENAI_FALLBACK_MODEL]
    assert "from now on" in caplog.text


def test_after_a_missing_model_later_calls_go_straight_to_the_fallback(monkeypatch):
    """One request per call after the first, so the timeout budget per breaker attempt holds."""
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "gpt-6.1-terra")
    create = _Create({"retired": _api_error(NotFoundError, 404, "model_not_found")})

    create_completion(create, model="retired", messages=[], temperature=0.7, max_output_tokens=10)
    create_completion(create, model="retired", messages=[], temperature=0.7, max_output_tokens=10)

    assert [c["model"] for c in create.calls] == ["retired", "gpt-6.1-terra", "gpt-6.1-terra"]


def test_a_missing_fallback_raises_instead_of_looping(monkeypatch):
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "only")
    create = _Create({"only": _api_error(NotFoundError, 404, "model_not_found")})

    with pytest.raises(NotFoundError):
        create_completion(create, model="only", messages=[], temperature=0.7, max_output_tokens=10)

    assert len(create.calls) == 1


def test_a_missing_fallback_after_a_missing_model_raises(monkeypatch):
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "also-gone")
    gone = _api_error(NotFoundError, 404, "model_not_found")
    create = _Create({"gone": gone, "also-gone": gone})

    with pytest.raises(NotFoundError):
        create_completion(create, model="gone", messages=[], temperature=0.7, max_output_tokens=10)

    assert [c["model"] for c in create.calls] == ["gone", "also-gone"]


def test_other_errors_are_not_retried_on_the_fallback():
    """A refused parameter or an outage is the breaker's to retry, not a model swap."""
    create = _Create({"m": _api_error(BadRequestError, 400, "unsupported_parameter")})

    with pytest.raises(BadRequestError):
        create_completion(create, model="m", messages=[], temperature=0.7, max_output_tokens=10)

    assert len(create.calls) == 1


def test_the_fallback_model_reads_its_env_with_blank_as_unset(monkeypatch):
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "  ")
    assert openai_fallback_model() == DEFAULT_OPENAI_FALLBACK_MODEL
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "custom")
    assert openai_fallback_model() == "custom"
