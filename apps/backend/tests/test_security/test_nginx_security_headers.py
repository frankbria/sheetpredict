"""Each security header is set once, at the edge, with one value (#1299).

Staging sent two different `X-Frame-Options` values (`DENY` from Next.js and
`SAMEORIGIN` from nginx), disclosed the nginx and Next.js versions, and had no
Content-Security-Policy or Permissions-Policy. The edge template is now the one
place these headers are set, so production inherits them through #832; the
frontend sets none.

A later `add_header` inside a `location` would silently drop every header pinned
here for that location; `test_nginx_noindex.py` refuses that.

Text-based for the same reason as its siblings: CI has no nginx binary.
"""

import re
from pathlib import Path

from tests.test_security.test_nginx_noindex import _server_blocks

NEXT_CONFIG = (
    Path(__file__).resolve().parents[4] / "apps" / "frontend" / "next.config.mjs"
)

#: The headers the HTTPS server block sends, each exactly once.
EXPECTED_HEADERS = {
    "Strict-Transport-Security",
    "X-Frame-Options",
    "X-Content-Type-Options",
    "Referrer-Policy",
    "Permissions-Policy",
    "Content-Security-Policy",
    "X-Robots-Tag",
}


def _https_block() -> str:
    blocks = [b for b in _server_blocks() if "listen 443" in b]
    assert len(blocks) == 1, "expected one :443 server block"
    return blocks[0]


def _headers(block: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for name, value in re.findall(
        r'^\s*add_header\s+(\S+)\s+("[^"]*"|\S+)\s+always;', block, re.M
    ):
        found.setdefault(name, []).append(value.strip('"'))
    return found


def _policy() -> dict[str, list[str]]:
    (value,) = _headers(_https_block())["Content-Security-Policy"]
    directives = (d.split() for d in value.split(";") if d.strip())
    return {d[0]: d[1:] for d in directives}


def test_the_https_block_sends_exactly_the_expected_headers_once_each():
    headers = _headers(_https_block())
    assert set(headers) == EXPECTED_HEADERS
    assert all(len(values) == 1 for values in headers.values()), headers


def test_framing_is_denied_one_way():
    assert _headers(_https_block())["X-Frame-Options"] == ["DENY"]
    assert _policy()["frame-ancestors"] == ["'none'"]


def test_no_obsolete_xss_header():
    assert "X-XSS-Protection" not in _headers(_https_block())


def test_every_server_block_hides_the_nginx_version():
    for block in _server_blocks():
        assert re.search(r"^\s*server_tokens off;", block, re.M), block[:200]


def test_permissions_policy_denies_the_device_features():
    (value,) = _headers(_https_block())["Permissions-Policy"]
    for feature in ("camera", "microphone", "geolocation", "payment", "usb"):
        assert f"{feature}=()" in value


def test_the_policy_allows_what_the_app_loads():
    policy = _policy()
    assert policy["default-src"] == ["'self'"]
    # Visit counts (#769) and error reports (#769) are fetches from the browser.
    assert "https://plausible.io" in policy["connect-src"]
    assert "https://*.sentry.io" in policy["connect-src"]
    # NextAuth's sign-in forms redirect to the providers.
    assert {"https://accounts.google.com", "https://github.com", "https://login.microsoftonline.com"} <= set(
        policy["form-action"]
    )
    assert policy["object-src"] == ["'none'"]
    assert policy["base-uri"] == ["'self'"]


def test_the_frontend_sets_no_security_headers_of_its_own():
    text = NEXT_CONFIG.read_text()
    assert "poweredByHeader: false" in text
    for name in EXPECTED_HEADERS:
        assert name not in text, f"{name} is set at the edge only"


def test_the_policy_is_enforced_not_report_only():
    """#1299: report-only blocks nothing; the edge sends the enforcing header only."""
    headers = _headers(_https_block())
    assert "Content-Security-Policy" in headers
    assert "Content-Security-Policy-Report-Only" not in headers
