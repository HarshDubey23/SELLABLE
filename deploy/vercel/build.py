"""Stage only the public sandbox code in a dedicated deployment folder."""
import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from mcp_server.http_server import landing  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("host")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", args.host):
        parser.error("Use the hostname only")
    target = args.output.resolve()
    target.mkdir(parents=True, exist_ok=True)
    if any(p.name not in {".vercel", ".gitignore"} for p in target.iterdir()):
        parser.error("Use an empty staging directory")
    files = ["server.json", "apps/__init__.py", "apps/api/__init__.py", "apps/api/products.py",
             "apps/api/catalog_extended.py", "apps/api/negotiation/__init__.py",
             "apps/api/negotiation/catalog_pricing.py", "mcp_server/__init__.py",
             "mcp_server/http_server.py", "mcp_server/_http.py", "mcp_server/server.py",
             "mcp_server/observability.py", "mcp_server/output_schemas.py", "mcp_server/store.py",
             "mcp_server/proof.py", "mcp_server/storefront.py", "mcp_server/check.py"]
    files.extend(p.relative_to(ROOT) for p in (ROOT / "apps/api/gateway").glob("*.py"))
    for rel in files:
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target / rel)
    (target / "api").mkdir()
    for rel in ("api/index.py", "vercel.json", "requirements.txt"):
        shutil.copyfile(Path(__file__).parent / rel, target / rel)
    (target / "index.html").write_text(landing(args.host, True), encoding="utf-8")


if __name__ == "__main__":
    main()
