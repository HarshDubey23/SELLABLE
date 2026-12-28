"""No live document may make a claim the evidence file does not support.

`scripts/verify_readme.py` already does this for the README. It was not
enough: `docs/SUBMISSION_DOSSIER.md` sat one directory away claiming 131
passing tests, "20 out of 20 attacks neutralized", "0% money loss" and
a rupee figure for fraud "prevented" — four claims the README's own guard
bans, in a document a reviewer is at least as likely to open. It has been
archived; this stops the next one.

The rule is narrow on purpose. It does not police prose. It bans a short
list of specific claims that are either false, unmeasured, or were
produced once by a seeded simulation and then quoted as an observation.
Anything under `docs/archive/` is exempt — that directory exists so
superseded documents can be kept without being mistaken for current ones.
"""
from __future__ import annotations

import ast
import json
import pathlib
import re
import subprocess
import sys
import tomllib

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]

# Documents a reviewer might read as current.
LIVE_DOCS = sorted(REPO.glob("*.md")) + sorted(
    p for p in (REPO / "docs").rglob("*.md")
    if "archive" not in p.relative_to(REPO).parts
)

# (pattern, why it must not appear in a live document)
BANNED = [
    (r"\b131 (passing|passed)", "stale test count; the real one is in truth.json"),
    (r"\b142 (passing|passed)", "stale test count from an earlier build"),
    (r"20 out of 20 attacks", "there are 8 adversarial scenarios, not 20"),
    (r"Attacks Blocked-20", "there are 8 adversarial scenarios, not 20"),
    (r"0% money loss", "not a measured quantity in this repository"),
    (r"Money Loss Rate-0%", "not a measured quantity in this repository"),
    (r"74,?861", "a seeded-simulation figure once quoted as a real loss"),
    (r"\b45\.02\b", "eval AOV figure whose provenance did not survive review"),
    (r"100% (secure|safe|unhackable)", "unfalsifiable security claim"),
    (r"zero vulnerabilit", "unfalsifiable security claim"),
    (r"cheapest on the internet", "an unprovable comparative claim"),
]

# HTML surfaces that no longer exist. A live document telling a reviewer to
# open one of these sends them somewhere that only redirects.
RETIRED_PAGES = [
    "/console", "/attack-ui", "/gateway-ui", "/audit-ui",
    "/audit/timeline", "/market-radar", "/discovery/ui",
]

# A document that tells a presenter NOT to say "100% secure" contains the
# phrase and is doing exactly the right thing. The guard therefore has to
# tell an endorsement from a prohibition: sections whose heading announces
# a list of things to avoid are skipped.
_PROHIBITION_HEADING = re.compile(
    r"^#+\s.*(not to say|never say|do not say|don't say|avoid|banned|"
    r"forbidden|must not)", re.IGNORECASE)


def _claiming_text(markdown: str) -> str:
    """The document minus its own don't-say lists."""
    kept: list[str] = []
    skipping = False
    for line in markdown.splitlines():
        if line.lstrip().startswith("#"):
            skipping = bool(_PROHIBITION_HEADING.match(line.strip()))
        if not skipping:
            kept.append(line)
    return "\n".join(kept)


@pytest.mark.parametrize("doc", LIVE_DOCS, ids=lambda p: str(p.relative_to(REPO)))
def test_no_live_document_makes_a_banned_claim(doc):
    text = _claiming_text(doc.read_text(encoding="utf-8", errors="replace"))
    offences = [
        f"{pattern!r} - {why}"
        for pattern, why in BANNED
        if re.search(pattern, text, re.IGNORECASE)
    ]
    assert offences == [], (
        f"{doc.relative_to(REPO)} makes claims that are not supported:\n  "
        + "\n  ".join(offences)
        + "\n\nEither remove the claim or move the document under docs/archive/.")


@pytest.mark.parametrize("doc", LIVE_DOCS, ids=lambda p: str(p.relative_to(REPO)))
def test_no_live_document_sends_a_reader_to_a_retired_page(doc):
    text = doc.read_text(encoding="utf-8", errors="replace")
    # Only a bare page reference counts, not a path inside apps/ or docs/.
    found = [
        page for page in RETIRED_PAGES
        if re.search(r"(?<![\w/])" + re.escape(page) + r"(?![\w/-])", text)
    ]
    assert found == [], (
        f"{doc.relative_to(REPO)} points a reader at retired pages: {found}. "
        f"They redirect rather than 404, but a current document should name "
        f"where the capability actually lives.")


def test_the_guard_covers_the_documents_that_matter():
    """A guard that silently stops matching files is not a guard."""
    names = {p.name for p in LIVE_DOCS}
    for expected in ("README.md", "WHAT_BROKE.md", "ARCHITECTURE.md"):
        assert expected in names, f"{expected} is no longer being checked"
    assert not any("archive" in p.parts for p in LIVE_DOCS), \
        "archived documents must stay exempt"
    assert len(LIVE_DOCS) >= 10, (
        f"only {len(LIVE_DOCS)} documents matched; the glob has probably "
        f"stopped finding them")


def test_the_prohibition_exemption_is_narrow():
    """The exemption must not become a way to smuggle a claim back in."""
    both = _claiming_text(
        "# Overview\n\nSELLABLE is 100% secure.\n\n"
        "## Things not to say\n\n- 100% secure\n")
    assert "100% secure" in both, \
        "a claim in a normal section must still be caught"

    warning_only = _claiming_text(
        "# Overview\n\nNothing claimed here.\n\n"
        "## Things not to say\n\n- 100% secure\n")
    assert "100% secure" not in warning_only, \
        "a don't-say list must not count as making the claim"


def test_mcp_readme_has_no_relative_links():
    """PyPI renders mcp_server/README.md on its own, so relative links break.

    Keep every link in it absolute. A link starting with ../ or ./ would
    point nowhere on the PyPI page, which is how the screenshots broke.
    """
    readme = (REPO / "mcp_server" / "README.md").read_text(encoding="utf-8")
    assert "](../" not in readme
    assert "](./" not in readme


def test_mcp_readme_lists_environment_variables():
    mcp = REPO / "mcp_server"
    reads = set()
    for path in mcp.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in {"os.environ.get", "os.getenv"}:
                key = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "key"), None)
            elif (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
                  and ast.unparse(node.value) == "os.environ"):
                key = node.slice
            else:
                continue
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value.startswith("SELLABLE_"):
                reads.add(key.value)

    assert reads, "No SELLABLE_ environment reads found in mcp_server/*.py"
    readme = (mcp / "README.md").read_text(encoding="utf-8")
    section = readme.partition("## Environment variables\n")[2].strip()
    table = section.split("\n\n", 1)[0]
    documented = set(re.findall(r"^\|\s*`(SELLABLE_\w+)`\s*\|", table, re.MULTILINE))
    missing = sorted(reads - documented)
    assert documented, f"No environment variable rows in the MCP README table. Missing: {missing}"
    assert not missing, f"Missing from the MCP README environment variable table: {missing}"


def _project_version():
    with (REPO / "pyproject.toml").open("rb") as source:
        return tomllib.load(source)["project"]["version"]


def test_documented_package_pins_match_project():
    expected = _project_version()
    docs = set(LIVE_DOCS) - {REPO / "CHANGELOG.md"}
    for folder in ("examples", "mcp_server", "sdk", "apps"):
        docs.update((REPO / folder).rglob("*.md"))
    docs.update((REPO / "mcp_server").rglob("*.html"))
    for doc in sorted(docs):
        text = doc.read_text(encoding="utf-8")
        for pin in re.findall(r"\bsellable[-_]mcp\s*==\s*([\w.+!-]+)", text, re.I):
            assert pin == expected, f"{doc.relative_to(REPO)} pins {pin}, expected {expected}"


def test_registry_versions_match_project():
    expected = _project_version()
    manifest = json.loads((REPO / "server.json").read_text(encoding="utf-8"))
    assert manifest["version"] == expected
    packages = [p for p in manifest["packages"] if p["identifier"] == "sellable-mcp"]
    assert packages, "Missing sellable-mcp package in server.json"
    for package in packages:
        assert package["version"] == expected


def test_server_versions_match_project():
    from mcp_server import http_server, server

    expected = _project_version()
    assert server.SERVER_INFO["version"] == expected
    assert http_server.Handler.server_version == f"sellable-mcp/{expected}"
    assert f"sellable-mcp=={expected} " in http_server.landing("localhost", False)


def test_sandbox_copies_report_the_project_version(tmp_path):
    """The sandboxes run a copy of the source, with no pyproject.toml and no installed package."""
    subprocess.run([sys.executable, "deploy/vercel/build.py", "localhost", str(tmp_path / "site")], cwd=REPO, check=True)
    shown = subprocess.run(
        [sys.executable, "-c", "from mcp_server.http_server import Handler; print(Handler.server_version)"],
        cwd=tmp_path / "site", capture_output=True, text=True, check=True)
    assert shown.stdout.strip() == f"sellable-mcp/{_project_version()}"
    assert "COPY server.json " in (REPO / "Dockerfile.mcp").read_text(encoding="utf-8")


def test_mcp_readme_documents_sandbox_url_options():
    readme = (REPO / "mcp_server" / "README.md").read_text(encoding="utf-8")
    section = readme.partition("### Sandbox mission URL options\n")[2].partition("\n### ")[0]
    for token in ("`budget`", "`2000`", "`100`", "`100000`", "`hours`", "`2`", "`1`", "`24`", "`category`", "`forbid`", "mission new"):
        assert token in section, f"Missing {token} in Sandbox mission URL options section"
