"""#1301: every deployed container's log is bounded.

Docker's default json-file driver keeps a container's stdout without limit, and the
box is shared: a full disk stops every site on it. Each service in the deploy compose
file must name a size-bounded driver: ``json-file`` with ``max-size`` and ``max-file``,
or ``local`` (bounded by default, but its caps are still pinned here so the size is a
choice, not an accident). The Privacy Policy promises size-capped rolling files and no
number of days (``legal.page.test.tsx``), which is what this configuration performs.

Parsed from the real file; ``test_images_built_once.py`` renders it with the real
``docker compose`` CLI, which resolves the YAML anchor the same way.
"""

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
COMPOSE_FILE = REPO_ROOT / "docker-compose.deploy.yml"
BOUNDED_DRIVERS = {"json-file", "local"}


def _services() -> dict[str, dict]:
    return yaml.safe_load(COMPOSE_FILE.read_text())["services"]


def _unbounded(name: str, service: dict) -> str | None:
    """Why this service's log is not bounded, or None when it is."""
    logging = service.get("logging") or {}
    driver = logging.get("driver")
    if driver not in BOUNDED_DRIVERS:
        return f"{name}: driver {driver!r} (want one of {sorted(BOUNDED_DRIVERS)})"
    options = logging.get("options") or {}
    missing = [key for key in ("max-size", "max-file") if not options.get(key)]
    return f"{name}: missing {missing}" if missing else None


def test_every_service_has_a_bounded_log():
    services = _services()
    assert services, "expected services in the deploy compose file"
    problems = [p for name, svc in services.items() if (p := _unbounded(name, svc))]
    assert not problems, problems


def test_the_cap_is_what_the_compose_comment_and_sizing_assume():
    """20m x 5 = 100 MB per container: about a week of backend access lines at
    ~70,000 requests a day. Changing it means re-doing that arithmetic in the file."""
    for name, service in _services().items():
        options = service["logging"]["options"]
        assert (options["max-size"], str(options["max-file"])) == ("20m", "5"), name


def test_an_unbounded_service_is_caught():
    """The check itself can fail: a service with no logging block, or a capless one."""
    assert _unbounded("x", {}) is not None
    assert _unbounded("x", {"logging": {"driver": "json-file"}}) is not None
    assert _unbounded("x", {"logging": {"driver": "syslog", "options": {"max-size": "1m", "max-file": "1"}}})
    assert _unbounded("x", {"logging": {"driver": "local", "options": {"max-size": "1m", "max-file": "2"}}}) is None
