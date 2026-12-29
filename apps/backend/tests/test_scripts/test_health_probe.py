"""#552: the probe fails on a dead subsystem that ``/health/ready`` reports around.

Staging's S3 bucket was 404 for weeks while ``/health/ready`` said ``ready`` — it is
Mongo-only by design (#503). The probe is what the scheduled workflow and the
post-deploy gate run, so it must assert on every per-subsystem status, never on
the HTTP code alone.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app import health_probe
from app.config import settings
from app.main import app


def _ready_transport(status_code: int, checks: dict) -> httpx.MockTransport:
    return httpx.MockTransport(
        lambda request: httpx.Response(status_code, json={"status": "x", "checks": checks})
    )


async def _healthy() -> dict:
    return {"status": "healthy", "latency_ms": 1.0}


async def _unhealthy() -> dict:
    return {"status": "unhealthy", "latency_ms": 1.0, "error": "unavailable"}


async def _not_configured() -> dict:
    return {"status": "not_configured", "latency_ms": 0}


async def _raising() -> dict:
    raise RuntimeError("boom")


@pytest.fixture
def s3_openai(monkeypatch):
    """Stub the fresh-process checks; the fresh Mongo ping is healthy unless a test
    says otherwise (its own real-connection tests are below)."""

    def _set(s3, openai, mongo=_healthy, signups=_healthy, models=_healthy, disk=_healthy):
        monkeypatch.setattr(health_probe, "check_s3_access", s3)
        monkeypatch.setattr(health_probe, "_host_disk", disk)
        monkeypatch.setattr(health_probe, "check_openai_api", openai)
        monkeypatch.setattr(health_probe, "_openai_model_lifecycle", models)
        monkeypatch.setattr(health_probe, "_fresh_mongo_ping", mongo)
        monkeypatch.setattr(health_probe, "_signup_rate", signups)

    return _set


def test_every_subsystem_healthy_exits_zero(s3_openai, capsys):
    s3_openai(_healthy, _healthy)
    transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})
    assert health_probe.main(transport=transport) == 0
    out = capsys.readouterr().out
    for line in (
        "ready: healthy",
        "mongodb: healthy",
        "mongodb_fresh: healthy",
        "s3: healthy",
        "openai: healthy",
        "openai_models: healthy",
        "host_disk: healthy",
    ):
        assert line in out
    assert "OK" in out


def test_dead_s3_behind_a_ready_200_is_a_failure(s3_openai, capsys):
    """The exact #552 scenario: readiness green, the bucket gone."""
    s3_openai(_unhealthy, _healthy)
    transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})
    assert health_probe.main(transport=transport) == 1
    out = capsys.readouterr().out
    assert "s3: unhealthy" in out
    assert "FAIL: s3" in out


def test_not_ready_503_names_mongodb(s3_openai, capsys):
    s3_openai(_healthy, _healthy)
    transport = _ready_transport(503, {"mongodb": {"status": "unhealthy"}})
    assert health_probe.main(transport=transport) == 1
    out = capsys.readouterr().out
    assert "ready: http 503" in out
    assert "mongodb: unhealthy" in out
    assert "FAIL: mongodb, ready" in out


def test_not_configured_counts_as_failure(s3_openai):
    """Staging must have S3 and OpenAI; mock mode there is a misconfiguration."""
    s3_openai(_healthy, _not_configured)
    transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})
    assert health_probe.main(transport=transport) == 1


def test_unreachable_service_and_raising_check_are_failures_not_crashes(s3_openai, capsys):
    s3_openai(_raising, _healthy)

    def _refuse(request):
        raise httpx.ConnectError("refused")

    assert health_probe.main(transport=httpx.MockTransport(_refuse)) == 1
    out = capsys.readouterr().out
    assert "ready: unreachable (ConnectError)" in out
    assert "s3: unreachable (RuntimeError)" in out


def test_malformed_check_entry_does_not_relabel_a_reached_service(s3_openai, capsys):
    """A future readiness shape drift must not turn a real 200 into `unreachable`."""
    s3_openai(_healthy, _healthy)
    transport = _ready_transport(200, {"mongodb": "healthy", "odd": None})
    assert health_probe.main(transport=transport) == 1  # `odd: None` is not healthy
    out = capsys.readouterr().out
    assert "ready: healthy" in out
    assert "mongodb: healthy" in out
    assert "odd: None" in out


def test_non_dict_checks_value_never_raises(s3_openai, capsys):
    s3_openai(_healthy, _healthy)
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"status": "ready", "checks": ["mongodb"]})
    )
    assert health_probe.main(transport=transport) == 0  # nothing parseable, nothing failing
    assert "ready: healthy" in capsys.readouterr().out


def test_missing_mongodb_uri_reads_as_a_config_gap(s3_openai, monkeypatch, capsys):
    s3_openai(_healthy, _healthy, mongo=health_probe._fresh_mongo_ping)
    monkeypatch.delenv("MONGODB_URI", raising=False)
    transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})
    assert health_probe.main(transport=transport) == 1
    assert "mongodb_fresh: not_configured" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_parses_the_real_readiness_response(setup_database, s3_openai, monkeypatch):
    """Against the real app and a real Mongo: the shape the probe reads is the shape
    ``/health/ready`` actually returns, and the fresh ping reaches the same server.
    (pytest binds Beanie to TEST_MONGODB_URI; the probe reads MONGODB_URI, as the
    container does, so point it at the same test server.)"""
    s3_openai(_healthy, _healthy, mongo=health_probe._fresh_mongo_ping)
    monkeypatch.setenv("MONGODB_URI", settings.TEST_MONGODB_URI)
    statuses = await health_probe.probe(transport=httpx.ASGITransport(app=app))
    assert statuses["ready"] == "healthy"
    assert statuses["mongodb"] == "healthy"
    assert statuses["mongodb_fresh"] == "healthy"


@pytest.mark.asyncio
async def test_stale_mongo_uri_fails_even_while_the_service_pool_is_fine(
    setup_database, s3_openai, monkeypatch
):
    """The #552 failure mode: the running service's pool authenticated before the
    rotation and still answers ``ready``; only a NEW connection sees the stale URI."""
    s3_openai(_healthy, _healthy, mongo=health_probe._fresh_mongo_ping)
    monkeypatch.setenv("MONGODB_URI", "mongodb://127.0.0.1:1")  # nothing listens
    monkeypatch.setattr(health_probe, "MONGO_TIMEOUT_MS", 300)
    statuses = await health_probe.probe(transport=httpx.ASGITransport(app=app))
    assert statuses["mongodb"] == "healthy", "the service's own pool is untouched"
    assert statuses["mongodb_fresh"].startswith("unreachable (")


class TestSignupRate:
    """#768 AC4: new accounts per day, with an alert threshold. The number that says
    a signup script is running; staging-health turns a breach into a P1 issue."""

    @pytest.fixture
    async def users(self, setup_database, monkeypatch):
        """The NextAuth adapter's `users` collection in the test database. Not a
        Beanie model, so `setup_database` does not clean it — this fixture does."""
        from datetime import UTC, datetime, timedelta

        from bson import ObjectId
        from motor.motor_asyncio import AsyncIOMotorClient

        monkeypatch.setenv("MONGODB_URI", settings.TEST_MONGODB_URI)
        monkeypatch.setenv("MONGODB_DB", settings.TEST_MONGODB_DB)
        client = AsyncIOMotorClient(settings.TEST_MONGODB_URI)
        coll = client[settings.TEST_MONGODB_DB]["users"]
        now = datetime.now(UTC)
        ids = [
            # _id is a fresh ObjectId per OAuth signup; its timestamp is the creation time
            ObjectId.from_datetime(now - timedelta(hours=1)),
            ObjectId.from_datetime(now - timedelta(hours=5)),
            ObjectId.from_datetime(now - timedelta(days=2)),
        ]
        await coll.insert_many([{"_id": i, "email": f"u{n}@example.com"} for n, i in enumerate(ids)])
        yield
        await coll.delete_many({"_id": {"$in": ids}})
        client.close()

    async def test_counts_only_the_last_24_hours(self, users, monkeypatch):
        monkeypatch.setenv("SIGNUP_ALERT_THRESHOLD_24H", "5")
        result = await health_probe._signup_rate()
        assert result["status"] == "healthy (2 new accounts in 24h, alert above 5)"

    async def test_the_count_is_taken_where_the_app_writes_or_not_at_all(self, users, monkeypatch):
        """#694: the probe once had its own default database name, which the app
        does not: with MONGODB_DB unset it counted an empty database as healthy."""
        monkeypatch.delenv("MONGODB_DB")

        with pytest.raises(RuntimeError, match="MONGODB_DB environment variable is not set"):
            await health_probe._signup_rate()

    async def test_above_the_threshold_is_unhealthy(self, users, monkeypatch):
        monkeypatch.setenv("SIGNUP_ALERT_THRESHOLD_24H", "1")
        result = await health_probe._signup_rate()
        assert result["status"] == "unhealthy (2 new accounts in 24h, alert above 1)"

    def test_a_healthy_count_passes_the_probe_and_is_printed(self, s3_openai, capsys):
        async def _signups():
            return {"status": "healthy (2 new accounts in 24h, alert above 100)"}

        s3_openai(_healthy, _healthy, signups=_signups)
        transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})
        assert health_probe.main(transport=transport) == 0
        assert "signups_24h: healthy (2 new accounts in 24h" in capsys.readouterr().out

    def test_a_breach_fails_the_probe(self, s3_openai, capsys):
        async def _signups():
            return {"status": "unhealthy (412 new accounts in 24h, alert above 100)"}

        s3_openai(_healthy, _healthy, signups=_signups)
        transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})
        assert health_probe.main(transport=transport) == 1
        assert "FAIL: signups_24h" in capsys.readouterr().out


def test_the_probe_loads_none_of_the_app_it_does_not_use():
    """#761: the probe runs hourly inside the backend container, beside two workers.

    It needs two check functions. Importing them used to run the routes package's
    init, which imported every route module and with them scikit-learn, SHAP and
    pandas: a third full copy of the app, 188 MB, for two HTTP calls. #530 emptied
    that init. A fresh interpreter, because this process has already imported it all.
    """
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    code = (
        "import json, sys\n"
        "import app.health_probe\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    result = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "PYTHONPATH": "."},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    loaded = json.loads(result.stdout.strip().splitlines()[-1])

    heavy = {name.split(".")[0] for name in loaded} & {"sklearn", "shap", "pandas", "numpy", "scipy", "optuna"}
    routes = [name for name in loaded if name.startswith("app.api.routes.")]
    assert heavy == set()
    assert routes == ["app.api.routes.health"]


def test_a_failing_check_prints_what_kind_of_failure_it_was():
    """#973: the alert read `openai: unhealthy`, and its cause was a 3-second timeout."""
    from app.health_probe import _is_healthy, _reported

    assert _reported({"status": "unhealthy", "error": "ReadTimeout"}) == "unhealthy (ReadTimeout)"
    assert _reported({"status": "unhealthy", "error": "http 401"}) == "unhealthy (http 401)"
    assert _reported({"status": "healthy", "latency_ms": 3}) == "healthy"
    assert not _is_healthy(_reported({"status": "unhealthy", "error": "ReadTimeout"}))


# --- #1295: the models the app calls must not be about to shut down ---------------


def _models_api(answers: dict[str, httpx.Response]) -> tuple[httpx.MockTransport, list[str]]:
    """OpenAI's ``GET /v1/models/{id}``, answering per model id, and the ids asked."""
    asked: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        model = request.url.path.rsplit("/", 1)[-1]
        asked.append(model)
        return answers.get(model, httpx.Response(404, json={"error": {"code": "model_not_found"}}))

    return httpx.MockTransport(handle), asked


def _model(model: str, shutdown_date: str | None) -> httpx.Response:
    return httpx.Response(200, json={"id": model, "object": "model", "shutdown_date": shutdown_date})


@pytest.fixture
def openai_models_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setenv("OPENAI_MODEL", "model-a")
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "model-b")


async def test_models_with_no_shutdown_date_are_healthy(openai_models_env):
    transport, asked = _models_api({"model-a": _model("model-a", None), "model-b": _model("model-b", None)})

    result = await health_probe._openai_model_lifecycle(transport)

    assert asked == ["model-a", "model-b"]
    assert health_probe._is_healthy(result["status"])
    assert "model-a, model-b" in result["status"]


async def test_a_model_shutting_down_inside_the_window_fails_and_names_the_date(openai_models_env):
    """The #1295 scenario: gpt-4o-mini carried shutdown_date 2027-01-14 for months."""
    soon = (datetime.now(UTC) + timedelta(days=30)).date().isoformat()
    transport, _ = _models_api({"model-a": _model("model-a", soon), "model-b": _model("model-b", None)})

    status = (await health_probe._openai_model_lifecycle(transport))["status"]

    assert not health_probe._is_healthy(status)
    assert f"model-a shuts down {soon}" in status


async def test_a_shutdown_beyond_the_window_is_still_healthy(openai_models_env):
    later = (datetime.now(UTC) + timedelta(days=health_probe.MODEL_SHUTDOWN_WARNING_DAYS + 30)).date()
    transport, _ = _models_api(
        {"model-a": _model("model-a", later.isoformat()), "model-b": _model("model-b", None)}
    )

    status = (await health_probe._openai_model_lifecycle(transport))["status"]

    assert health_probe._is_healthy(status)


async def test_a_missing_fallback_fails(openai_models_env):
    transport, _ = _models_api({"model-a": _model("model-a", None)})

    status = (await health_probe._openai_model_lifecycle(transport))["status"]

    assert status == "unhealthy (model-b not found)"


async def test_a_refused_key_names_only_the_status(openai_models_env):
    transport, _ = _models_api(
        {m: httpx.Response(401, json={"error": {"message": "Incorrect API key sk-test-not-a-real-key"}})
         for m in ("model-a", "model-b")}
    )

    status = (await health_probe._openai_model_lifecycle(transport))["status"]

    assert status == "unhealthy (model-a: http 401; model-b: http 401)"
    assert "sk-" not in status


async def test_one_model_named_twice_is_asked_once(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setenv("OPENAI_MODEL", "model-a")
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "model-a")
    transport, asked = _models_api({"model-a": _model("model-a", None)})

    await health_probe._openai_model_lifecycle(transport)

    assert asked == ["model-a"]


@pytest.mark.parametrize(
    "answer, expected",
    [
        (httpx.Response(200, text="<html>not json</html>"), "model-a: unreadable answer"),
        (httpx.Response(200, json={}), "model-a: unreadable answer"),
        (httpx.Response(200, json=None), "model-a: unreadable answer"),
        (httpx.Response(200, json=[]), "model-a: unreadable answer"),
        (httpx.Response(200, json={"id": "model-a"}), "model-a: unreadable answer"),
        (httpx.Response(200, json={"id": "model-a", "shutdown_date": "soon"}), "model-a: unreadable shutdown_date"),
    ],
)
async def test_an_unreadable_answer_fails_the_check_not_the_probe(openai_models_env, answer, expected):
    transport, _ = _models_api({"model-a": answer, "model-b": _model("model-b", None)})

    status = (await health_probe._openai_model_lifecycle(transport))["status"]

    assert status == f"unhealthy ({expected})"


@pytest.mark.parametrize("shape", ["epoch", "zulu"])
async def test_other_date_shapes_are_read(openai_models_env, shape):
    soon = datetime.now(UTC) + timedelta(days=10)
    value = int(soon.timestamp()) if shape == "epoch" else soon.strftime("%Y-%m-%dT%H:%M:%SZ")
    transport, _ = _models_api({"model-a": _model("model-a", value), "model-b": _model("model-b", None)})

    status = (await health_probe._openai_model_lifecycle(transport))["status"]

    assert f"model-a shuts down {soon.date().isoformat()}" in status


async def test_the_model_id_is_encoded_into_the_path(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setenv("OPENAI_MODEL", "odd/model?x")
    monkeypatch.setenv("OPENAI_FALLBACK_MODEL", "odd/model?x")
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        return _model("odd/model?x", None)

    await health_probe._openai_model_lifecycle(httpx.MockTransport(handle))

    assert seen == ["/v1/models/odd%2Fmodel%3Fx"]


async def test_no_key_is_a_config_gap():
    """The suite pins OPENAI_API_KEY blank (#1089); staging must have one."""
    assert await health_probe._openai_model_lifecycle() == {"status": "not_configured"}


def test_a_model_about_to_shut_down_fails_the_probe(s3_openai, capsys):
    async def shutting_down() -> dict:
        return {"status": "unhealthy (model-a shuts down 2027-01-14)"}

    s3_openai(_healthy, _healthy, models=shutting_down)
    transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})

    assert health_probe.main(transport=transport) == 1
    out = capsys.readouterr().out
    assert "openai_models: unhealthy (model-a shuts down 2027-01-14)" in out
    assert "FAIL: openai_models" in out


# --- #1301: a filling host disk is seen before it stops the app ----------------------


@pytest.mark.parametrize(
    ("used", "free", "expected"),
    [
        (85, 15, "healthy (85% used, alert above 85%)"),
        (86, 14, "unhealthy (86% used, alert above 85%)"),
        (10, 90, "healthy (10% used, alert above 85%)"),
        (0, 0, "unhealthy (100% used, alert above 85%)"),
    ],
)
def test_the_disk_verdict_turns_above_the_threshold(used, free, expected):
    assert health_probe._disk_status(used, free) == expected


async def test_the_disk_check_measures_the_real_filesystem():
    """No stub: the check reads this machine's root filesystem and states a percentage."""
    status = (await health_probe._host_disk())["status"]
    import re

    assert re.fullmatch(r"(healthy|unhealthy) \(\d+% used, alert above 85%\)", status), status


def test_a_full_disk_fails_the_probe(s3_openai, capsys):
    async def _full():
        return {"status": health_probe._disk_status(95, 5)}

    s3_openai(_healthy, _healthy, disk=_full)
    transport = _ready_transport(200, {"mongodb": {"status": "healthy"}})
    assert health_probe.main(transport=transport) == 1
    out = capsys.readouterr().out
    assert "host_disk: unhealthy (95% used, alert above 85%)" in out
    assert "FAIL: host_disk" in out
