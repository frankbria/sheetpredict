"""#829/#833: production runs what staging ran, promoted by hand, with a rollback.

`deploy-production.yml` builds nothing. A promote reads the record of what staging
runs, checks that staging's deploy of that commit passed, and deploys those digests;
a rollback deploys production's previous record. `scripts/deploy/read_record.sh`
reads either record and refuses one that is missing or malformed, so a workflow can
never deploy half a record or a tag.
"""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
READ_RECORD = REPO_ROOT / "scripts" / "deploy" / "read_record.sh"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "deploy-production.yml"

COMMIT = "c8c9ecca" + "0" * 28 + "beef"
BACKEND = "ghcr.io/frankbria/sheetpredict/backend@sha256:" + "a" * 64
FRONTEND = "ghcr.io/frankbria/sheetpredict/frontend@sha256:" + "b" * 64
RECORD = f"APP_VERSION={COMMIT}\nBACKEND_IMAGE={BACKEND}\nFRONTEND_IMAGE={FRONTEND}\n"


def _read(box: Path, record: str | None = None) -> subprocess.CompletedProcess:
    env = {"PATH": os.environ["PATH"], "DEPLOY_PATH": str(box)}
    if record is not None:
        env["RECORD"] = record
    return subprocess.run(
        ["bash", str(READ_RECORD)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


# ── read_record.sh ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("record", "file"),
    [
        (None, ".deploy-images.env"),
        ("current", ".deploy-images.env"),
        ("previous", ".deploy-images.previous.env"),
    ],
)
def test_it_prints_the_three_lines_of_the_record_asked_for(tmp_path, record, file):
    (tmp_path / file).write_text("# written by deploy_images.sh\n" + RECORD)

    run = _read(tmp_path, record)

    assert run.returncode == 0, run.stderr
    assert run.stdout == RECORD


def test_the_last_value_of_a_name_wins(tmp_path):
    older = RECORD.replace("a" * 64, "f" * 64)
    (tmp_path / ".deploy-images.env").write_text(older + RECORD)

    assert _read(tmp_path).stdout == RECORD


def test_a_missing_record_prints_nothing(tmp_path):
    run = _read(tmp_path, "previous")

    assert (run.returncode, run.stdout) == (2, "")
    assert ".deploy-images.previous.env" in run.stderr


@pytest.mark.parametrize(
    "broken",
    [
        RECORD.replace(BACKEND, "ghcr.io/frankbria/sheetpredict/backend:latest"),
        RECORD.replace(FRONTEND, "ghcr.io/frankbria/sheetpredict/frontend:" + COMMIT),
        RECORD.replace(COMMIT, "previous"),
        RECORD.replace(f"FRONTEND_IMAGE={FRONTEND}\n", ""),
    ],
    ids=["backend tag", "frontend tag", "no commit", "half a record"],
)
def test_a_malformed_record_prints_nothing(tmp_path, broken):
    (tmp_path / ".deploy-images.env").write_text(broken)

    run = _read(tmp_path)

    assert run.returncode == 2
    assert run.stdout == "", "a refused record must not reach $GITHUB_OUTPUT at all"


def test_an_unknown_record_name_is_refused(tmp_path):
    (tmp_path / ".deploy-images.env").write_text(RECORD)

    assert _read(tmp_path, "../../etc/passwd").returncode == 2


# ── the workflow ─────────────────────────────────────────────────────────────


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _on(doc: dict) -> dict:
    # PyYAML reads the bare key `on` as True.
    return doc.get("on", doc.get(True))


def _steps_text(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def test_it_runs_only_when_asked_and_only_from_main():
    doc = _workflow()

    assert set(_on(doc)) == {"workflow_dispatch"}
    assert _on(doc)["workflow_dispatch"]["inputs"]["mode"]["options"] == [
        "promote",
        "rollback",
    ]
    for job in doc["jobs"].values():
        assert "github.ref == 'refs/heads/main'" in job["if"]


def test_nothing_is_built_and_production_is_its_own_environment():
    doc = _workflow()
    text = WORKFLOW.read_text()

    assert "build_images.sh" not in text and "docker build" not in text
    assert "packages: write" not in text, "promotion pushes nothing"
    production = doc["jobs"]["deploy-production"]
    assert production["environment"] == "Production"
    assert doc["jobs"]["staging-record"]["environment"] == "Development"
    assert doc["concurrency"] == {
        "group": "deploy-production",
        "cancel-in-progress": False,
    }


def test_a_promote_deploys_exactly_the_digests_staging_runs():
    doc = _workflow()
    staging = doc["jobs"]["staging-record"]
    production = doc["jobs"]["deploy-production"]

    assert "scripts/deploy/read_record.sh" in _steps_text(staging)
    assert staging["outputs"] == {
        "app_version": "${{ steps.record.outputs.APP_VERSION }}",
        "backend": "${{ steps.record.outputs.BACKEND_IMAGE }}",
        "frontend": "${{ steps.record.outputs.FRONTEND_IMAGE }}",
    }
    choose = next(s for s in production["steps"] if s.get("id") == "images")
    assert (
        choose["env"]["STAGING_BACKEND"]
        == "${{ needs.staging-record.outputs.backend }}"
    )
    assert (
        choose["env"]["STAGING_FRONTEND"]
        == "${{ needs.staging-record.outputs.frontend }}"
    )
    deploy = next(s for s in production["steps"] if s["name"] == "Deploy over SSH")
    assert deploy["env"]["BACKEND_IMAGE"] == "${{ steps.images.outputs.BACKEND_IMAGE }}"
    assert (
        deploy["env"]["FRONTEND_IMAGE"] == "${{ steps.images.outputs.FRONTEND_IMAGE }}"
    )
    assert "scripts/deploy/deploy_images.sh" in deploy["run"]


def test_a_promote_needs_a_passed_staging_run_of_these_exact_images():
    """A green run for the commit is not enough: a re-run can rebuild the images and
    fail its gate, and a run can skip the deploy. Only the digests a run's health gate
    passed, which it uploads as `staging-passed`, approve the record."""
    staging = _workflow()["jobs"]["staging-record"]
    check = next(
        s for s in staging["steps"] if s["name"] == "Check staging passed these images"
    )

    assert "actions/workflows/deploy.yml/runs?branch=main" in check["run"]
    assert "head_sha=$APP_VERSION" in check["run"] and "status=success" in check["run"]
    assert "gh run download" in check["run"] and "--name staging-passed" in check["run"]
    assert '= "$want" ]' in check["run"], "the uploaded lines must equal the record"
    for name in ("APP_VERSION", "BACKEND_IMAGE", "FRONTEND_IMAGE"):
        assert check["env"][name] == f"${{{{ steps.record.outputs.{name} }}}}"
    assert check["run"].rstrip().endswith("exit 1")
    assert staging["permissions"] == {"contents": "read", "actions": "read"}


def test_staging_uploads_only_the_images_its_health_gate_passed():
    deploy = yaml.safe_load((REPO_ROOT / ".github/workflows/deploy.yml").read_text())[
        "jobs"
    ]["deploy-staging"]
    names = [step["name"] for step in deploy["steps"]]
    record = deploy["steps"][names.index("Record the images that passed")]
    upload = deploy["steps"][names.index("Upload the images that passed")]

    assert names.index("Health check") < names.index("Record the images that passed")
    assert names.index("Record the images that passed") < names.index(
        "Upload the images that passed"
    )
    for step in (record, upload):
        # No `failure()`/`always()`: a failed gate stops the job before these steps.
        assert step["if"] == "steps.preflight.outputs.configured == 'true'"
    assert record["env"] == {
        "APP_VERSION": "${{ github.sha }}",
        "BACKEND_IMAGE": "${{ needs.build-images.outputs.backend }}",
        "FRONTEND_IMAGE": "${{ needs.build-images.outputs.frontend }}",
    }
    assert upload["with"]["name"] == "staging-passed"


def test_a_rollback_reads_productions_previous_record_and_skips_staging():
    doc = _workflow()
    production = doc["jobs"]["deploy-production"]
    choose = next(s for s in production["steps"] if s.get("id") == "images")

    assert "RECORD=previous ON_BOX_FORWARD=RECORD" in choose["run"]
    assert "inputs.mode == 'promote'" in doc["jobs"]["staging-record"]["if"]
    assert "inputs.mode == 'rollback'" in production["if"]
    assert "needs.staging-record.result == 'success'" in production["if"]


def test_production_runs_the_same_health_gate_as_staging():
    production = _steps_text(_workflow()["jobs"]["deploy-production"])

    for gate in (
        "http://localhost:8010/health/ready",
        "python -m app.health_probe",
        "scripts/deploy/frontend_probe.sh",
    ):
        assert gate in production


def test_production_uses_its_own_key_file_and_removes_it():
    production = _workflow()["jobs"]["deploy-production"]

    assert production["env"]["SSH_KEY_FILE"].endswith("/production_key")
    last = production["steps"][-1]
    assert last["if"] == "always()" and 'rm -f "$SSH_KEY_FILE"' in last["run"]


def test_missing_production_secrets_fail_the_run_instead_of_skipping():
    """Asked for by hand, a silent no-op would read as a deploy that happened."""
    production = _workflow()["jobs"]["deploy-production"]
    preflight = production["steps"][1]

    assert preflight["name"] == "Check deploy secrets are configured"
    assert "::error::" in preflight["run"] and "exit 1" in preflight["run"]
    assert "configured=false" not in preflight["run"]
    for name in ("SSH_KEY", "HOST", "SSH_KNOWN_HOSTS", "DEPLOY_USER", "DEPLOY_PATH"):
        assert f'missing+=("{name}")' in preflight["run"]
