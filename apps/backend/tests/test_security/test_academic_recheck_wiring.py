"""The daily Academic re-check runs the module, keeps stderr on the box, and can
tell a run that printed nothing from a clean one."""

from collections import Counter
from pathlib import Path

import yaml

from app.billing.academic_recheck import report

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "academic-recheck.yml"
STEP = "Re-check Academic subscriptions in the backend container"


def _step(name: str) -> dict:
    doc = yaml.safe_load(WORKFLOW.read_text())
    return next(s for s in doc["jobs"]["recheck"]["steps"] if s.get("name") == name)


def test_it_runs_the_module_with_apply_and_discards_the_containers_stderr():
    run = _step(STEP)["run"]
    assert "python -m app.billing.academic_recheck --apply 2>/dev/null" in run


def test_the_did_it_run_check_matches_the_modules_first_line():
    first = report(Counter(), Counter(), applied=False)[0]
    assert first.startswith("academic subscriptions: ")
    assert "grep -q '^academic subscriptions: '" in _step(STEP)["run"]


def test_a_failure_opens_a_deduplicated_issue_and_a_clean_run_closes_it():
    doc = yaml.safe_load(WORKFLOW.read_text())
    steps = {s.get("name"): s for s in doc["jobs"]["recheck"]["steps"]}
    assert steps["Report the failure on an issue"]["if"] == "failure() || cancelled()"
    assert (
        "'Academic re-check is failing'"
        in steps["Report the failure on an issue"]["run"]
    )
    assert (
        steps["Close a recovered alert"]["if"] == "steps.recheck.outcome == 'success'"
    )
