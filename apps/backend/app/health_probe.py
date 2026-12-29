"""Per-subsystem staging probe (#552): ``python -m app.health_probe``.

``/health`` is liveness and ``/health/ready`` is deliberately MongoDB-only (#503),
so neither says anything about S3 or OpenAI — the staging bucket was 404 for
weeks while every automated signal stayed green. The scheduled
``staging-health.yml`` workflow and the post-deploy gate in ``deploy.yml`` run
this inside the backend container, where it:

* GETs ``/health/ready`` on the RUNNING service — proves the workers booted and
  the service's own Mongo pool authenticates;
* opens a brand-new Mongo connection (``mongodb_fresh``) and runs
  ``check_s3_access`` / ``check_openai_api`` in THIS fresh process with the
  container's env — new connections each run, so a stale credential fails here
  the moment the env file is wrong, not at the next restart. The service's own
  pool authenticated before any rotation and keeps working until then (SCRAM is
  per connection), which is exactly how the Atlas rotation hid for three weeks.

It also asks OpenAI whether the configured model and its fallback still exist and
are not due to shut down within 90 days (``openai_models``, #1295).

It also counts the accounts created in the last 24 hours (``signups_24h``, #768)
from the NextAuth ``users`` collection and fails above
``SIGNUP_ALERT_THRESHOLD_24H`` — the number that says a signup script is running.

And it fails when the host disk is more than ``DISK_ALERT_PERCENT`` full
(``host_disk``, #1301): container logs, images and volumes share that disk, and a
full disk stops the app.

Exit 0 only when every status is ``healthy`` (optionally followed by a
parenthesised detail). ``not_configured`` is a failure on purpose: staging must
have S3 and OpenAI (upload is the first product step).
"""

import asyncio
import os
import shutil
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from app.api.routes.health import check_openai_api, check_s3_access
from app.billing.plans import _env_positive_int
from app.config import resolve_database_name
from app.utils.openai_client import openai_fallback_model, openai_model

DEFAULT_URL = "http://localhost:8000"
MONGO_TIMEOUT_MS = 10_000
OPENAI_MODELS_URL = "https://api.openai.com/v1/models/"
#: A model OpenAI will shut down within this many days fails the probe (#1295).
#: OpenAI's stated policy (platform.openai.com/docs/deprecations, "Model deprecation
#: notice periods") is at least six months' notice for a generally available model,
#: so the alert should open with about three months left to move.
MODEL_SHUTDOWN_WARNING_DAYS = 90
#: The probe runs in the backend container, whose root is an overlay2 mount. statfs on
#: an overlay mount reports its upper layer's filesystem, which is the host filesystem
#: holding Docker's data root: the one the container logs (json-file), images and
#: volumes fill. So the container's own ``/`` measures the disk that matters.
DISK_PATH = "/"
#: Used share of the disk above which ``host_disk`` is unhealthy (#1301).
DISK_ALERT_PERCENT = 85


async def _fresh_mongo_ping() -> dict[str, Any]:
    """Ping Mongo over a connection created right now, from ``MONGODB_URI``."""
    uri = os.environ.get("MONGODB_URI")
    if not uri:
        return {"status": "not_configured"}  # a config gap, not a network one
    client: AsyncIOMotorClient[Any] = AsyncIOMotorClient(
        uri, serverSelectionTimeoutMS=MONGO_TIMEOUT_MS
    )
    try:
        await client.admin.command("ping")
    finally:
        client.close()
    return {"status": "healthy"}


async def _signup_rate() -> dict[str, Any]:
    """Accounts the NextAuth adapter created in the last 24 hours.

    The adapter stores no creation time, but every OAuth signup inserts a fresh
    ``ObjectId`` ``_id`` whose embedded timestamp is that time — so the count is
    one indexed range query on ``_id``. Same database as the app (``MONGODB_DB``,
    which the frontend adapter must share, #545).
    """
    threshold = _env_positive_int("SIGNUP_ALERT_THRESHOLD_24H", 100)
    since = ObjectId.from_datetime(datetime.now(UTC) - timedelta(hours=24))
    uri = os.environ["MONGODB_URI"]
    # The app's own choice of database, by the app's own rule (#694): a default of
    # this probe's would count signups somewhere the app does not write them.
    database = resolve_database_name(uri, os.getenv("MONGODB_DB"))
    client: AsyncIOMotorClient[Any] = AsyncIOMotorClient(
        uri, serverSelectionTimeoutMS=MONGO_TIMEOUT_MS
    )
    try:
        users = client[database]["users"]
        count = await users.count_documents({"_id": {"$gte": since}})
    finally:
        client.close()
    verdict = "healthy" if count <= threshold else "unhealthy"
    return {"status": f"{verdict} ({count} new accounts in 24h, alert above {threshold})"}


async def _openai_model_lifecycle(
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Whether the models the app calls (``OPENAI_MODEL`` and its fallback) still
    exist and are not due to shut down within ``MODEL_SHUTDOWN_WARNING_DAYS`` (#1295).

    gpt-4o-mini's 2027-01-14 shutdown was on OpenAI's deprecations page for three
    months before anyone here noticed. The models API reports ``shutdown_date`` on
    each model, so the hourly probe now opens the staging alert in time.
    """
    api_key = os.getenv("OPENAI_API_KEY") or ""
    if not api_key:
        return {"status": "not_configured"}
    models = list(dict.fromkeys((openai_model(), openai_fallback_model())))
    cutoff = datetime.now(UTC).date() + timedelta(days=MODEL_SHUTDOWN_WARNING_DAYS)
    problems: list[str] = []
    async with httpx.AsyncClient(transport=transport, timeout=10.0) as client:
        for model in models:
            response = await client.get(
                OPENAI_MODELS_URL + quote(model, safe=""),
                headers={"Authorization": f"Bearer {api_key}"},
            )
            problems.extend(_model_problem(model, response, cutoff))
    if problems:
        return {"status": f"unhealthy ({'; '.join(problems)})"}
    return {"status": f"healthy ({', '.join(models)}: no shutdown within {MODEL_SHUTDOWN_WARNING_DAYS} days)"}


def _model_problem(model: str, response: httpx.Response, cutoff: date) -> list[str]:
    """What is wrong with one model's answer, if anything. Only the model name, an
    HTTP status and a date are reported: this output reaches a public issue."""
    if response.status_code == 404:
        return [f"{model} not found"]
    if response.status_code != 200:
        return [f"{model}: http {response.status_code}"]
    shutdown = _shutdown_date(response)
    if shutdown is None:
        return []
    if isinstance(shutdown, str):
        return [f"{model}: {shutdown}"]
    return [f"{model} shuts down {shutdown.isoformat()}"] if shutdown <= cutoff else []


def _shutdown_date(response: httpx.Response) -> date | str | None:
    """The model's announced shutdown date; None when none is announced, or a short
    reason when the answer cannot be read (which fails the check rather than the probe)."""
    try:
        body = response.json()
    except ValueError:
        return "unreadable answer"
    if not isinstance(body, dict) or "id" not in body or "shutdown_date" not in body:
        return "unreadable answer"  # no model metadata is not "no shutdown"
    raw = body["shutdown_date"]
    if raw in (None, ""):
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return datetime.fromtimestamp(raw, UTC).date()
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).date()
    except ValueError:
        return "unreadable shutdown_date"


async def _host_disk() -> dict[str, Any]:
    """How full the host filesystem holding Docker's data is (see ``DISK_PATH``)."""
    usage = shutil.disk_usage(DISK_PATH)
    return {"status": _disk_status(usage.used, usage.free)}


def _disk_status(used: int, free: int) -> str:
    """The verdict for a disk with ``used`` bytes taken and ``free`` available to
    unprivileged writers, as ``df`` counts it (blocks reserved for root count as
    neither)."""
    percent = 100 * used / (used + free) if used + free else 100.0
    verdict = "healthy" if percent <= DISK_ALERT_PERCENT else "unhealthy"
    return f"{verdict} ({percent:.0f}% used, alert above {DISK_ALERT_PERCENT}%)"


def _is_healthy(status: str) -> bool:
    return status == "healthy" or status.startswith("healthy (")


async def _ready(
    base_url: str, transport: httpx.AsyncBaseTransport | None
) -> tuple[int, dict[str, Any]]:
    async with httpx.AsyncClient(base_url=base_url, transport=transport, timeout=10.0) as client:
        response = await client.get("/health/ready")
    try:
        body = response.json()
    except ValueError:
        body = {}
    return response.status_code, body if isinstance(body, dict) else {}


async def probe(
    base_url: str = DEFAULT_URL, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, str]:
    """Status per subsystem. Never raises: a check that blows up is reported as
    ``unreachable``, which fails the probe like any other non-``healthy`` status."""
    statuses: dict[str, str] = {}
    body: dict[str, Any] = {}
    try:
        code, body = await _ready(base_url, transport)
    except Exception as exc:
        statuses["ready"] = f"unreachable ({type(exc).__name__})"
    else:
        statuses["ready"] = "healthy" if code == 200 else f"http {code}"
    # Parsed outside the try so a malformed entry can't relabel a reached service.
    statuses.update(_ready_checks(body))
    statuses.update(await _fresh_statuses())
    return statuses


def _ready_checks(body: dict[str, Any]) -> dict[str, str]:
    """The per-check statuses in the readiness body, tolerant of any shape so the
    "never raises" contract holds on drift."""
    checks = body.get("checks")
    return {
        name: str(check.get("status")) if isinstance(check, dict) else str(check)
        for name, check in (checks.items() if isinstance(checks, dict) else ())
    }


async def _fresh_statuses() -> dict[str, str]:
    """The checks run in this fresh process (a new Mongo connection, S3, OpenAI, the
    signup rate, the host disk). One that raises is ``unreachable``."""
    statuses: dict[str, str] = {}
    fresh = (
        ("mongodb_fresh", _fresh_mongo_ping),
        ("s3", check_s3_access),
        ("openai", check_openai_api),
        ("openai_models", _openai_model_lifecycle),
        ("signups_24h", _signup_rate),
        ("host_disk", _host_disk),
    )
    for name, check_fn in fresh:
        try:
            statuses[name] = _reported(await check_fn())
        except Exception as exc:
            statuses[name] = f"unreachable ({type(exc).__name__})"
    return statuses


def _reported(check: dict) -> str:
    """The status, and for a failure the kind the check names (#973): a class name or an
    HTTP status, never an error message, since this output reaches a public issue."""
    status = str(check.get("status"))
    kind = check.get("error")
    return f"{status} ({kind})" if kind and status != "healthy" else status


def main(transport: httpx.AsyncBaseTransport | None = None) -> int:
    statuses = asyncio.run(probe(os.getenv("HEALTH_PROBE_URL", DEFAULT_URL), transport))
    for name, status in statuses.items():
        print(f"{name}: {status}")
    failing = sorted(name for name, status in statuses.items() if not _is_healthy(status))
    if failing:
        print(f"FAIL: {', '.join(failing)}")
        return 1
    print("OK: every dependency healthy")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
