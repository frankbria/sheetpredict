"""Legal/config guard tests for the project license (issues #260, AGPL-3.0 since 2026-12-28).

The committed ``LICENSE`` once was a wrong-product copy-paste that contradicted the
README. These static guards keep the AGPL-3.0 declaration correct and
self-consistent across LICENSE, NOTICE, README and every place the code states it.
They read files only (no services) so they run in the service-free CI lane.
"""

import re
from pathlib import Path

import pytest

# apps/backend/tests/test_security/test_license.py -> repo root is 4 parents up.
REPO_ROOT = Path(__file__).resolve().parents[4]
LICENSE = REPO_ROOT / "LICENSE"
NOTICE = REPO_ROOT / "NOTICE"
README = REPO_ROOT / "README.md"

HOLDER = "Noatak Enterprises, LLC"
SOURCE_URL = "https://github.com/frankbria/sheetpredict"
SPDX = "AGPL-3.0-or-later"


@pytest.fixture(scope="module")
def license_text() -> str:
    return LICENSE.read_text(encoding="utf-8")


def test_license_is_the_verbatim_agpl_3_text(license_text: str) -> None:
    """GNU's file, byte for byte (gnu.org/licenses/agpl-3.0.txt): attribution lives in
    NOTICE, so nothing is prepended to the licence itself."""
    import hashlib

    digest = hashlib.sha256(LICENSE.read_bytes()).hexdigest()
    assert digest == "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"
    assert license_text.startswith("                    GNU AFFERO GENERAL PUBLIC LICENSE")
    # A previous licence must not survive alongside it.
    assert "Apache License" not in license_text
    assert "CodeFRAME" not in license_text


def test_notice_names_the_product_holder_and_source() -> None:
    notice = NOTICE.read_text(encoding="utf-8")
    assert "SheetPredict" in notice
    assert HOLDER in notice
    assert SOURCE_URL in notice
    assert "GNU Affero General Public License" in notice
    # The §13 offer for users of the hosted service, and the earlier Apache releases.
    assert "section 13" in notice
    assert "Apache License, Version 2.0" in notice


def test_readme_states_the_same_license() -> None:
    readme = README.read_text(encoding="utf-8")
    assert "GNU Affero General Public License" in readme
    assert "license-AGPL" in readme  # the badge
    # Apache appears only in the note on the earlier releases, never as the licence.
    assert "Licensed under the [Apache" not in readme


@pytest.mark.parametrize(
    "manifest",
    ["apps/backend/pyproject.toml", "apps/frontend/package.json"],
)
def test_every_package_manifest_declares_the_license(manifest: str) -> None:
    text = (REPO_ROOT / manifest).read_text(encoding="utf-8")
    assert re.search(rf'license"?\s*[=:]\s*"{re.escape(SPDX)}"', text), (
        f"{manifest} must declare license {SPDX!r}"
    )


@pytest.mark.asyncio
async def test_root_endpoint_states_license_and_source() -> None:
    from app.main import root

    payload = await root()
    assert payload["license"] == SPDX
    assert payload["source_code"] == SOURCE_URL
    assert "section 13" in payload["source_offer"]
    assert SOURCE_URL in payload["source_offer"]


# ── The legal pages must name the same entity as NOTICE ──────────────────
# `company.ts` is the single source for what the Terms and Privacy pages say the
# contracting party IS, and it had "Noaysk Enterprises" — an entity that does not
# exist — while the LICENSE and README correctly said "Noatak". The published legal
# pages therefore named the wrong company, which is worse than naming none: those
# pages are what Stripe's reviewers, regulators and customers read before an account
# exists, and terms signed with a non-existent party are not obviously enforceable.
#
# It survived because the test that "covers" it, `__tests__/app/legal.page.test.tsx`,
# asserts the pages render `COMPANY.legalEntity` — reading the same constant it is
# checking, so any spelling passes. Same shape as #406, where the suite built the
# expected URL with the same expression as the code. The assertion below is against
# the LITERAL holder string, which is the only version that can fail.
COMPANY_TS = REPO_ROOT / "apps" / "frontend" / "lib" / "legal" / "company.ts"


def test_legal_pages_name_the_same_entity_as_the_license() -> None:
    src = COMPANY_TS.read_text(encoding="utf-8")
    m = re.search(r"legalEntity:\s*'([^']+)'", src)
    assert m, f"legalEntity not found in {COMPANY_TS}"
    entity = m.group(1)
    # Anchored, not a bare prefix: `startswith(HOLDER)` also accepts
    # "Noatak Enterprises, LLCs" and "…LLC2", so the guard against a wrong value
    # would pass on the class of typo it exists to catch. The entity is either
    # exactly the holder, or the holder followed by the `, dba …` trading name.
    assert entity == HOLDER or entity.startswith(HOLDER + ","), (
        f"company.ts names '{entity}', but NOTICE names "
        f"'{HOLDER}'. The Terms and Privacy pages render this string, so the two "
        f"must agree — change both or neither."
    )


# ── One business on every surface (#1297) ────────────────────────────────
# The site, the emails and the Stripe account must name the same operator. The
# consulting business's trade name once stood on the Terms, Privacy Policy, NOTICE
# and README; a customer who sees a different name on the site, the receipt and the
# card statement is more likely to dispute the charge.
OPERATOR = "Noatak Enterprises, LLC, dba SheetPredict"
_DBA = re.compile(r"Noatak Enterprises, LLC,? dba ([A-Za-z][\w-]*)")


def _tracked_text_files() -> list[Path]:
    import subprocess

    listed = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO_ROOT, capture_output=True, check=True
    )
    return [REPO_ROOT / name for name in listed.stdout.decode().split("\0") if name]


def test_the_legal_pages_name_the_operator_exactly() -> None:
    src = COMPANY_TS.read_text(encoding="utf-8")
    assert f"legalEntity: '{OPERATOR}'" in src


def test_no_tracked_file_names_another_trade_name_for_the_operator() -> None:
    offenders = []
    for path in _tracked_text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        for match in _DBA.finditer(text):
            if match.group(1) != "SheetPredict":
                offenders.append(f"{path.relative_to(REPO_ROOT)}: dba {match.group(1)}")
    assert not offenders, f"the operator is '{OPERATOR}' everywhere (#1297): {offenders}"


def test_the_trade_name_pattern_catches_the_old_name() -> None:
    old = "Noatak Enterprises, LLC, " + "dba Bria Strategy Group"  # split so this file passes
    assert _DBA.search(old).group(1) == "Bria"
    assert _DBA.search(OPERATOR).group(1) == "SheetPredict"


def test_support_mail_is_on_the_product_domain() -> None:
    from app.config import SUPPORT_EMAIL

    src = COMPANY_TS.read_text(encoding="utf-8")
    assert SUPPORT_EMAIL == "support@sheetpredict.app"
    assert "supportEmail: 'support@sheetpredict.app'" in src
    assert "privacyEmail: 'privacy@sheetpredict.app'" in src
