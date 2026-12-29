"""OpenAI's spending cap: every surface that can reach a model, when OpenAI refuses for quota.

Once the account's monthly cap is spent, OpenAI answers 429 `insufficient_quota` until the
cap is raised. That can never succeed on retry, so the breaker does not retry it; each
surface answers with its rule-based fallback (or, for chat, which has none, a plain 503);
the reserved `ai_calls` unit goes back; and the refusal is one ERROR per outage, naming the
cause without the provider's text, rather than one per call.

The paid OpenAI API is the one fake: a client raising the exception the SDK raises for that
answer. Everything else is the real route against the test database.
"""
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import openai
import pytest
from tenacity import RetryError

from app.billing import metering
from app.models.dataset import DatasetMetadata, SchemaField
from app.models.ml_model import MLModel
from app.models.user_data import UserData
from app.services.ai_chat import ai_chat_service
from app.services.ai_orchestration_service import ai_orchestration_service
from app.services.dataset_summarization import dataset_summarization_service
from app.services.error_analysis_service import error_analysis_service
from app.services.evaluation_explanation_service import evaluation_explanation_service
from app.utils import ai_summary, openai_quota
from app.utils.circuit_breaker import get_circuit_breaker, with_circuit_breaker

TEST_USER = "test_user_123"
PROVIDER_TEXT = "You exceeded your current quota"
ALERT = "OpenAI refused: spending cap reached (insufficient_quota)"


def _refusal(code: str = "insufficient_quota") -> openai.RateLimitError:
    """What the SDK raises for the answer (`OpenAI._make_status_error_from_response`):
    the 429 response, and the body's inner `error` object as `body`, which sets `.code`."""
    payload = {"error": {"code": code, "type": code, "message": PROVIDER_TEXT}}
    response = httpx.Response(
        429, json=payload, request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    )
    return openai.RateLimitError(f"Error code: 429 - {payload}", response=response, body=payload["error"])


def _refusing_client() -> MagicMock:
    client = MagicMock()
    client.chat.completions.create.side_effect = _refusal()
    return client


def _replying_client(text: str) -> MagicMock:
    client = MagicMock()
    client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content=text))], model="gpt-test"
    )
    return client


@pytest.fixture(autouse=True)
def _fresh_breaker_and_alert():
    """The `openai` breaker and the outage flag are process-wide."""
    get_circuit_breaker("openai").reset()
    openai_quota.reset()
    yield
    get_circuit_breaker("openai").reset()
    openai_quota.reset()


def _errors(caplog) -> list[logging.LogRecord]:
    """Every ERROR but Redis's own (the suite runs without Redis)."""
    return [
        r for r in caplog.records
        if r.levelno >= logging.ERROR and r.name != "app.services.redis_cache"
    ]


def _assert_alerted_once_plainly(caplog) -> None:
    errors = _errors(caplog)
    assert [r.getMessage() for r in errors if ALERT in r.getMessage()] and len(errors) == 1, [
        r.getMessage() for r in errors
    ]
    assert not any(PROVIDER_TEXT in r.getMessage() for r in caplog.records)


# --- seeds ---------------------------------------------------------------------------------


async def _user_data() -> UserData:
    doc = UserData(
        user_id=TEST_USER,
        filename="churn.csv",
        original_filename="churn.csv",
        file_path=f"datasets/{TEST_USER}/churn.csv",
        s3_url="s3://test-bucket/churn.csv",
        num_rows=5,
        num_columns=2,
        data_schema=[],
        is_processed=True,
        data_preview=[{"age": 41, "churned": 0}, {"age": 22, "churned": 1}],
    )
    await doc.insert()
    return doc


async def _dataset_metadata(dataset_id: str) -> None:
    await DatasetMetadata(
        user_id=TEST_USER,
        dataset_id=dataset_id,
        filename="data.csv",
        original_filename="data.csv",
        file_type="csv",
        file_path=f"datasets/{TEST_USER}/{dataset_id}/data.csv",
        s3_url=f"s3://test-bucket/{dataset_id}.csv",
        num_rows=1000,
        num_columns=2,
        columns=["age", "city"],
        is_processed=True,
        data_schema=[
            SchemaField(field_name="age", field_type="numeric", inferred_dtype="int64",
                        unique_values=80, missing_values=50),
            SchemaField(field_name="city", field_type="categorical", inferred_dtype="object",
                        unique_values=12, missing_values=0),
        ],
    ).insert()


async def _model(model_id: str) -> None:
    await MLModel(
        user_id=TEST_USER,
        dataset_id="dataset_123",
        model_id=model_id,
        name=f"Model {model_id}",
        problem_type="binary_classification",
        algorithm="Random Forest",
        target_column="target",
        feature_names=["f1", "f2"],
        cv_score=0.85,
        test_score=0.82,
        metrics={"cv_score": 0.85, "test_score": 0.82, "training_time": 1.0},
        training_time=1.0,
        model_size=1024,
        n_samples_train=100,
        n_features=2,
        model_path="s3://test-bucket/models/u/m/model.pkl",
        evaluation_data_path="s3://test-bucket/models/u/m/evaluation_data.json",
    ).insert()


ARTIFACTS = {
    "problem_type": "binary_classification",
    "y_test": [0, 1, 1, 0, 1, 0, 1, 1, 0, 0] * 3,
    "y_pred": [0, 1, 0, 0, 1, 0, 1, 1, 1, 0] * 3,
    "y_proba": [[0.8, 0.2], [0.3, 0.7]] * 15,
    "class_labels": ["0", "1"],
    "X_test": [[float(i), float(i % 3)] for i in range(30)],
    "feature_names": ["f1", "f2"],
    "created_at": "2026-06-11T00:00:00+00:00",
}


def _stored_artifacts():
    """Evaluation artifacts live in S3; the stored arrays are what training wrote."""
    return patch(
        "app.services.metrics_service.MetricsService.load_evaluation_artifacts",
        new=AsyncMock(return_value=ARTIFACTS),
    )


# --- every surface -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chat_answers_a_plain_503_and_refunds(setup_database, async_authorized_client, monkeypatch, caplog):
    client = _refusing_client()
    monkeypatch.setitem(vars(ai_chat_service), "client", client)

    response = await async_authorized_client.post("/api/v1/ai/chat", json={"message": "hi", "context": ""})

    assert response.status_code == 503, response.text
    assert response.json()["detail"] == "AI chat is temporarily unavailable. Please try again later."
    assert client.chat.completions.create.call_count == 1  # never retried
    assert await metering.usage_for(TEST_USER, "ai_calls") == 0
    _assert_alerted_once_plainly(caplog)


@pytest.mark.asyncio
async def test_summarize_serves_the_rule_based_summary(setup_database, async_authorized_client, monkeypatch, caplog):
    client = _refusing_client()
    monkeypatch.setitem(vars(dataset_summarization_service), "client", client)
    doc = await _user_data()

    response = await async_authorized_client.post(f"/api/v1/ai/summarize/{doc.id}")

    assert response.status_code == 200, response.text
    assert response.json()["model_used"] == "fallback"
    assert client.chat.completions.create.call_count == 1
    assert await metering.usage_for(TEST_USER, "ai_calls") == 0
    _assert_alerted_once_plainly(caplog)


@pytest.mark.asyncio
async def test_recommend_tools_serves_the_rule_based_answer(setup_database, async_authorized_client, monkeypatch, caplog):
    client = _refusing_client()
    monkeypatch.setitem(vars(ai_orchestration_service), "client", client)
    await _dataset_metadata("ds_cap_rec")

    response = await async_authorized_client.post(
        "/api/v1/ai/recommend-tools", json={"dataset_id": "ds_cap_rec", "objective": "feature_engineering"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["generated_by"] == "rule_based"
    assert response.json()["recommendations"]
    assert client.chat.completions.create.call_count == 1
    assert await metering.usage_for(TEST_USER, "ai_calls") == 0
    _assert_alerted_once_plainly(caplog)


@pytest.mark.asyncio
async def test_stage_guidance_serves_the_rule_based_answer(setup_database, async_authorized_client, monkeypatch, caplog):
    client = _refusing_client()
    monkeypatch.setitem(vars(ai_orchestration_service), "client", client)
    await _dataset_metadata("ds_cap_stage")

    response = await async_authorized_client.post(
        "/api/v1/ai/stage-guidance", json={"dataset_id": "ds_cap_stage", "stage": "deployment"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["generated_by"] == "rule_based"
    assert response.json()["guidance_summary"]
    assert client.chat.completions.create.call_count == 1
    assert await metering.usage_for(TEST_USER, "ai_calls") == 0
    _assert_alerted_once_plainly(caplog)


@pytest.mark.asyncio
async def test_evaluation_serves_the_rule_based_report_card(setup_database, async_authorized_client, monkeypatch, caplog):
    client = _refusing_client()
    monkeypatch.setitem(vars(evaluation_explanation_service), "client", client)
    await _model("m_cap_eval")

    with _stored_artifacts():
        response = await async_authorized_client.get("/api/v1/ml/m_cap_eval/evaluation")

    assert response.status_code == 200, response.text
    assert response.json()["partial"] is False
    assert response.json()["ai_explanation"]["generated_by"] == "fallback"
    assert client.chat.completions.create.call_count == 1
    assert await metering.usage_for(TEST_USER, "ai_calls") == 0
    _assert_alerted_once_plainly(caplog)


@pytest.mark.asyncio
async def test_error_analysis_serves_the_rule_based_suggestions(setup_database, async_authorized_client, monkeypatch, caplog):
    client = _refusing_client()
    monkeypatch.setitem(vars(error_analysis_service), "client", client)
    await _model("m_cap_err")

    with _stored_artifacts():
        response = await async_authorized_client.get("/api/v1/ml/m_cap_err/errors")

    assert response.status_code == 200, response.text
    assert response.json()["suggestions_generated_by"] == "fallback"
    assert response.json()["suggestions"]
    assert client.chat.completions.create.call_count == 1
    assert await metering.usage_for(TEST_USER, "ai_calls") == 0
    _assert_alerted_once_plainly(caplog)


@pytest.mark.asyncio
async def test_the_upload_summary_is_left_unset_without_an_error_per_upload(setup_database, monkeypatch, caplog):
    """The background summary after an upload (no `ai_calls` unit: it rides the upload)."""
    import pandas as pd

    from app.api.routes.secure_upload import generate_ai_summary_safe

    client = _refusing_client()
    monkeypatch.setattr(ai_summary, "client", client)
    first, second = await _user_data(), await _user_data()

    assert await ai_summary.generate_dataset_summary(str(first.id)) is None
    await generate_ai_summary_safe(str(second.id), pd.DataFrame({"age": [41, 22]}))

    assert client.chat.completions.create.call_count == 2  # one each, never retried
    assert (await UserData.get(first.id)).aiSummary is None
    assert (await UserData.get(second.id)).aiSummary is None
    _assert_alerted_once_plainly(caplog)


@pytest.mark.asyncio
async def test_a_second_refused_request_does_not_alert_again(setup_database, async_authorized_client, monkeypatch, caplog):
    monkeypatch.setitem(vars(ai_chat_service), "client", _refusing_client())

    for _ in range(2):
        response = await async_authorized_client.post("/api/v1/ai/chat", json={"message": "hi", "context": ""})
        assert response.status_code == 503

    _assert_alerted_once_plainly(caplog)
    assert await metering.usage_for(TEST_USER, "ai_calls") == 0


# --- the breaker ---------------------------------------------------------------------------


def _breaker_wrapped(client: MagicMock, service: str):
    @with_circuit_breaker(service, max_attempts=2, exceptions=(openai.OpenAIError, Exception))
    async def call():
        return client.chat.completions.create()

    get_circuit_breaker(service).reset()
    return call


@pytest.mark.usefixtures("ai_ceiling_open")
@pytest.mark.asyncio
async def test_the_alert_rearms_once_openai_answers_again(caplog):
    client = _refusing_client()
    call = _breaker_wrapped(client, "openai_cap_rearm")

    for _ in range(2):
        with pytest.raises(Exception):
            await call()
    client.chat.completions.create.side_effect = None
    client.chat.completions.create.return_value = "ok"
    assert await call() == "ok"
    client.chat.completions.create.side_effect = _refusal()
    with pytest.raises(Exception):
        await call()

    alerts = [r for r in _errors(caplog) if ALERT in r.getMessage()]
    assert len(alerts) == 2  # the first outage, then the next one after recovery
    assert client.chat.completions.create.call_count == 4  # no refusal was retried


@pytest.mark.usefixtures("ai_ceiling_open")
@pytest.mark.asyncio
async def test_an_ordinary_rate_limit_is_still_retried_and_does_not_claim_the_cap(caplog):
    client = MagicMock()
    client.chat.completions.create.side_effect = _refusal("rate_limit_exceeded")
    call = _breaker_wrapped(client, "openai_cap_ratelimit")

    with pytest.raises(RetryError):  # tenacity's, once the attempts are spent
        await call()

    assert client.chat.completions.create.call_count == 2
    assert not openai_quota.refused()
    assert not any(ALERT in r.getMessage() for r in caplog.records)


def test_the_refusal_is_counted_for_alerting():
    from app.middleware.metrics import ai_provider_refusals

    before = ai_provider_refusals.labels(reason="insufficient_quota")._value.get()
    openai_quota.report_refusal()
    openai_quota.report_refusal()

    assert ai_provider_refusals.labels(reason="insufficient_quota")._value.get() == before + 2
