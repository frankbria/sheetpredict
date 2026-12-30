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
    request = next(
        s for s in production["steps"] if s["name"] == "Write the deploy request"
    )
    assert request["env"] == {
        "MODE": "${{ inputs.mode }}",
        "APP_VERSION": "${{ needs.staging-record.outputs.app_version }}",
        "BACKEND_IMAGE": "${{ needs.staging-record.outputs.backend }}",
        "FRONTEND_IMAGE": "${{ needs.staging-record.outputs.frontend }}",
    }
    assert "/var/lib/prod-deploy/sheetpredict/request" in request["run"]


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


def test_a_rollback_names_no_images_and_skips_staging():
    """The box rolls back to its own previous record; CI cannot name what to roll to."""
    doc = _workflow()
    production = doc["jobs"]["deploy-production"]
    request = next(
        s for s in production["steps"] if s["name"] == "Write the deploy request"
    )

    assert "printf 'MODE=rollback\\n' > request" in request["run"]
    assert "inputs.mode == 'promote'" in doc["jobs"]["staging-record"]["if"]
    assert "inputs.mode == 'rollback'" in production["if"]
    assert "needs.staging-record.result == 'success'" in production["if"]


def test_ci_gets_neither_root_nor_docker_nor_nginx_on_the_shared_box():
    """CI logs in as the unprivileged deploy user over Tailscale SSH (no key), and its
    only privileged act is the root-owned wrapper, run with no arguments. Nothing it
    sends lands in a remote command line."""
    production = _workflow()["jobs"]["deploy-production"]
    text = _steps_text(production)

    assert production["env"]["DEPLOY_USER"] == "${{ vars.DEPLOY_USER }}"
    assert production["permissions"] == {"packages": "read"}
    remote = [
        line.split('"$DEPLOY_USER@$HOST" ', 1)[1]
        for line in text.splitlines()
        if '"$DEPLOY_USER@$HOST" ' in line
    ]
    assert remote == [
        "'cat > /var/lib/prod-deploy/sheetpredict/request' < request",
        "'sudo -n /usr/local/sbin/prod-deploy-sheetpredict'",
    ]
    for absent in ("SSH_KEY", "on_box.sh", "nginx", "docker ", "DEPLOY_PATH"):
        assert absent not in text, absent
    assert not any(
        "SSH_KEY" in str(step.get("env", {})) for step in production["steps"]
    )


def test_missing_production_settings_fail_the_run_instead_of_skipping():
    """Asked for by hand, a silent no-op would read as a deploy that happened."""
    production = _workflow()["jobs"]["deploy-production"]
    preflight = production["steps"][0]

    assert preflight["name"] == "Check deploy settings are configured"
    assert "::error::" in preflight["run"] and "exit 1" in preflight["run"]
    for name in ("HOST", "SSH_KNOWN_HOSTS", "DEPLOY_USER"):
        assert f'missing+=("{name} (' in preflight["run"]


# ── prod-deploy-sheetpredict (the root wrapper) ─────────────────────────────

WRAPPER = REPO_ROOT / "scripts" / "deploy" / "prod-deploy-sheetpredict"
PROMOTE = (
    f"MODE=promote\nAPP_VERSION={COMMIT}\n"
    f"BACKEND_IMAGE={BACKEND}\nFRONTEND_IMAGE={FRONTEND}\n"
)


def _parse(request: str) -> subprocess.CompletedProcess:
    """Source the wrapper (which then deploys nothing) and parse one request."""
    script = (
        f'source "{WRAPPER}"; parse_request; '
        'printf "%s|%s|%s|%s\\n" "$MODE" "$APP_VERSION" "$BACKEND_IMAGE" "$FRONTEND_IMAGE"'
    )
    return subprocess.run(
        ["bash", "-c", script],
        input=request,
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_the_wrapper_accepts_a_promote_of_three_well_formed_values():
    result = _parse(PROMOTE)

    assert result.returncode == 0, result.stderr
    assert result.stdout == f"promote|{COMMIT}|{BACKEND}|{FRONTEND}\n"


def test_the_wrapper_accepts_a_bare_rollback():
    result = _parse("MODE=rollback\n")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "rollback|||\n"


@pytest.mark.parametrize(
    ("request_text", "reason"),
    [
        (PROMOTE.replace(COMMIT, COMMIT[:12]), "APP_VERSION"),
        (PROMOTE.replace(COMMIT, COMMIT.upper()), "APP_VERSION"),
        (PROMOTE.replace(BACKEND, BACKEND.replace("@sha256:", ":")), "BACKEND_IMAGE"),
        (
            PROMOTE.replace(BACKEND, BACKEND.replace("sheetpredict/", "other/")),
            "BACKEND_IMAGE",
        ),
        (PROMOTE.replace(FRONTEND, BACKEND), "FRONTEND_IMAGE"),
        (PROMOTE.replace("MODE=promote", "MODE=build"), "MODE"),
        (PROMOTE + "MODE=rollback\n", "more than four"),
        (
            PROMOTE.replace("APP_VERSION=", "MODE=promote\nAPP_VERSION=", 1).replace(
                "FRONTEND_IMAGE=" + FRONTEND + "\n", ""
            ),
            "twice",
        ),
        (PROMOTE.replace("MODE=promote", "MODE=promote;id"), "not NAME=value"),
        (PROMOTE.replace("MODE=promote", "PATH=/tmp"), "not NAME=value"),
        ("MODE=rollback\nAPP_VERSION=" + COMMIT + "\n", "names no images"),
        ("", "MODE"),
    ],
)
def test_the_wrapper_refuses_a_malformed_request(request_text, reason):
    result = _parse(request_text)

    assert result.returncode == 1
    assert "REFUSED" in result.stderr and reason in result.stderr
    assert result.stdout == ""


def test_the_wrapper_fixes_where_and_what_it_deploys():
    text = WRAPPER.read_text()

    for fixed in (
        "LIVE_DIR=/opt/sheetpredict",
        "REQ_DIR=/var/lib/prod-deploy/$APP",
        "IMAGES=ghcr.io/frankbria/sheetpredict",
        "HEALTH_URL=http://localhost:8010/health/ready",
    ):
        assert fixed in text
    # Only a merged commit's scripts run as root.
    assert "compare/$APP_VERSION...main" in text
    assert text.index("then require_on_main;") < text.index(
        'deploy_images.sh" </dev/null'
    )
    # Nothing from the caller's environment survives into the deploy.
    assert "exec /usr/bin/env -i PROD_DEPLOY_CLEAN=1" in text
    assert "(( $# == 0 )) || die" in text
    # The request file: only deploy may write it, and it is no other file's link.
    assert """stat -c '%U %a %h' "$request_file")" == "deploy 600 1" ]]""" in text


def test_the_wrapper_runs_the_same_health_gate_as_staging():
    text = WRAPPER.read_text()

    for gate in (
        "python -m app.health_probe",
        "scripts/deploy/frontend_probe.sh",
        "grep -q '^frontend: '",
    ):
        assert gate in text
    staging = (REPO_ROOT / ".github/workflows/deploy.yml").read_text()
    assert "http://localhost:8010/health/ready" in staging


def _on_main(
    tmp_path: Path, answer: str, curl_exit: int = 0
) -> subprocess.CompletedProcess:
    """Run require_on_main against a stand-in curl that prints GitHub's answer."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "answer.json").write_text(answer)
    curl = bin_dir / "curl"
    curl.write_text(f'#!/bin/bash\ncat "{tmp_path}/answer.json"\nexit {curl_exit}\n')
    curl.chmod(0o755)
    return subprocess.run(
        [
            "bash",
            "-c",
            f'source "{WRAPPER}"; set -o pipefail; APP_VERSION={COMMIT}; require_on_main',
        ],
        env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize("status", ["ahead", "identical"])
def test_the_wrapper_deploys_a_commit_github_reports_on_main(tmp_path, status):
    result = _on_main(tmp_path, f'{{"status": "{status}"}}')

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("answer", "curl_exit"),
    [
        ('{"status": "behind"}', 0),
        ('{"status": "diverged"}', 0),
        ("<html>rate limited</html>", 0),
        ('{"message": "Not Found"}', 22),
        ("", 6),
    ],
)
def test_the_wrapper_refuses_a_commit_not_shown_on_main(tmp_path, answer, curl_exit):
    """A branch commit, an unreadable answer or no answer at all is refused, never waved through."""
    result = _on_main(tmp_path, answer, curl_exit)

    assert result.returncode == 1
    assert "REFUSED" in result.stderr


def test_a_request_is_used_once_and_a_failed_gate_has_its_own_exit():
    text = WRAPPER.read_text()

    read = text.index('head -c 1024 -- "$request_file"')
    emptied = text.index(': >"$request_file"')
    assert read < emptied < text.index("parse_request <<<")
    assert "scripts/deploy/backend_state.sh" in text
    assert 'one rollback returns to the previous record)" 4' in text


def test_the_wrapper_refuses_a_live_tree_root_does_not_own(tmp_path):
    """Root runs the live checkout's scripts, so a tree anyone else owns runs nothing."""
    deploy = tmp_path / "scripts" / "deploy"
    deploy.mkdir(parents=True)
    (deploy / "deploy_images.sh").write_text("#!/bin/bash\n")
    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{WRAPPER}"; LIVE_DIR="{tmp_path}"; require_root_owned_tree',
        ],
        env={"PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert os.getuid() != 0, "run as root, this test proves nothing"
    assert result.returncode == 1
    assert f"{tmp_path} is not owned by root" in result.stderr


def test_only_a_promote_asks_github_and_the_tree_is_checked_first():
    text = WRAPPER.read_text()
    run = text[text.index("run_deploy() {") :]

    assert run.index("require_root_owned_tree") < run.index("parse_request <<<")
    assert (
        "if [[ $MODE == promote ]]; then require_on_main; else read_previous; fi" in run
    )
    # Nothing the deploy starts inherits the lock's descriptor.
    assert 'deploy_images.sh" </dev/null 9>&-' in run
    assert "health_gate 9>&-" in run


# ── MODE=job: the app's own daily jobs, from an exact list ───────────────────


@pytest.mark.parametrize("job", ["reconcile", "academic-recheck", "backup-check"])
def test_the_wrapper_accepts_each_listed_job(job):
    result = _parse(f"MODE=job\nJOB={job}\n")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "job|||\n"


@pytest.mark.parametrize(
    ("request_text", "reason"),
    [
        ("MODE=job\nJOB=reconcile-all\n", "JOB must be one of"),
        ("MODE=job\nJOB=deploy\n", "JOB must be one of"),
        ("MODE=job\n", "JOB must be one of"),
        ("MODE=job\nJOB=reconcile;id\n", "not NAME=value"),
        ("MODE=job\nJOB=reconcile\nAPP_VERSION=" + COMMIT + "\n", "names no images"),
        (
            PROMOTE.replace(f"FRONTEND_IMAGE={FRONTEND}\n", "JOB=reconcile\n"),
            "only MODE=job",
        ),
        ("MODE=rollback\nJOB=backup-check\n", "only MODE=job"),
    ],
)
def test_the_wrapper_refuses_a_job_off_its_list(request_text, reason):
    result = _parse(request_text)

    assert result.returncode == 1
    assert "REFUSED" in result.stderr and reason in result.stderr


def _job(
    tmp_path: Path, job: str, fail: dict[str, int] | None = None, stat: str = "root 600"
) -> tuple[subprocess.CompletedProcess, list[str]]:
    """Run one job against a stand-in live tree whose compose.sh logs each module it is asked
    to run and exits with the status `fail` gives that module (0 otherwise)."""
    deploy = tmp_path / "live" / "scripts" / "deploy"
    ops = tmp_path / "live" / "scripts" / "ops"
    deploy.mkdir(parents=True)
    ops.mkdir()
    log = tmp_path / "calls.log"
    cases = "".join(f'  *"{m}"*) exit {s} ;;\n' for m, s in (fail or {}).items())
    compose = deploy / "compose.sh"
    compose.write_text(
        f'#!/bin/bash\necho "$*" >> "{log}"\necho "ran: ${{*: -2}}"\n'
        f'case "$*" in\n{cases}esac\nexit 0\n'
    )
    compose.chmod(0o755)
    (ops / "verify-backup-config.sh").write_text(
        f'echo "atlas: $ATLAS_PUBLIC_KEY $ATLAS_GROUP_ID $ATLAS_CLUSTER_NAME ${{#ATLAS_PRIVATE_KEY}}" >> "{log}"\n'
        "exit ${VERIFY_EXIT:-0}\n"
    )
    env_file = tmp_path / "atlas.env"
    env_file.write_text(
        "ATLAS_PUBLIC_KEY=pub\nATLAS_PRIVATE_KEY=secret-value\nATLAS_GROUP_ID=grp\n"
        "ATLAS_CLUSTER_NAME=cl\nPATH=/evil\n"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "stat").write_text(f'#!/bin/bash\necho "{stat}"\n')
    (bin_dir / "stat").chmod(0o755)
    result = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{WRAPPER}"; set -euo pipefail; LIVE_DIR="{tmp_path}/live"; '
            f'ATLAS_ENV="{env_file}"; JOB={job}; run_job',
        ],
        env={"PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return result, log.read_text().splitlines() if log.exists() else []


def test_reconcile_runs_between_two_counts(tmp_path):
    result, calls = _job(tmp_path, "reconcile")

    assert result.returncode == 0, result.stderr
    modules = [call.split("2>/dev/null sh ", 1)[1] for call in calls]
    assert modules == [
        "app.billing.subscription_counts before",
        "app.billing.reconcile_subscriptions --apply",
        "app.billing.subscription_counts after",
    ]
    # The container's stderr stays on the box; the module runs in the backend service.
    assert calls[0].startswith(
        'exec -T backend sh -c exec python -m "$@" 2>/dev/null sh '
    )
    assert result.stdout.endswith("[prod-deploy] job reconcile exited 0\n")


def test_reconcile_status_passes_through_with_its_job_line(tmp_path):
    result, calls = _job(tmp_path, "reconcile", {"reconcile_subscriptions": 5})

    assert result.returncode == 5
    assert len(calls) == 3
    assert "[prod-deploy] job reconcile exited 5" in result.stdout


def test_without_the_first_count_nothing_is_applied(tmp_path):
    result, calls = _job(tmp_path, "reconcile", {"counts before": 3})

    assert result.returncode == 3
    assert calls == [calls[0]] and "before" in calls[0]
    assert "[prod-deploy] job reconcile exited 3" in result.stdout


def test_a_failed_second_count_fails_a_clean_reconcile(tmp_path):
    result, _ = _job(tmp_path, "reconcile", {"counts after": 3})

    assert result.returncode == 3


def test_the_academic_recheck_runs_with_apply(tmp_path):
    result, calls = _job(tmp_path, "academic-recheck", {"academic_recheck": 1})

    assert result.returncode == 1
    assert [call.split("2>/dev/null sh ", 1)[1] for call in calls] == [
        "app.billing.academic_recheck --apply"
    ]
    assert "[prod-deploy] job academic-recheck exited 1" in result.stdout


def test_the_backup_check_reads_only_its_four_names_from_the_root_only_file(tmp_path):
    result, calls = _job(tmp_path, "backup-check")

    assert result.returncode == 0, result.stderr
    # The four values reach the check (the secret only by length here); PATH= does not.
    assert calls == ["atlas: pub grp cl 12"]
    assert "secret-value" not in result.stdout + result.stderr
    assert "[prod-deploy] job backup-check exited 0" in result.stdout


@pytest.mark.parametrize("stat", ["frank 600", "root 644"])
def test_the_backup_check_refuses_a_key_file_others_can_read_or_write(tmp_path, stat):
    result, calls = _job(tmp_path, "backup-check", stat=stat)

    assert result.returncode == 2
    assert calls == []
    assert "missing settings:" in result.stdout


def test_a_job_deploys_nothing_and_reads_no_registry_token():
    run = WRAPPER.read_text()
    run = run[run.index("run_deploy() {") :]
    job = run.index("if [[ $MODE == job ]]; then")

    assert run.index("parse_request <<<") < job
    assert (
        job
        < run.index("then require_on_main;")
        < run.index("read -r -t 15 registry_user")
    )
    assert "run_job 9>&-" in run
