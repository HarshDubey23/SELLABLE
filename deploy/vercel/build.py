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
    parser.add_argument("--collection", action="store_true", help="Fetch featured products and images")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9.-]+", args.host):
        parser.error("Use the hostname only")
    target = args.output.resolve()
    target.mkdir(parents=True, exist_ok=True)
    if any(p.name not in {".vercel", ".gitignore"} for p in target.iterdir()):
        parser.error("Use an empty staging directory")
    files = ["apps/__init__.py", "apps/api/__init__.py", "apps/api/products.py",
             "apps/api/catalog_extended.py", "apps/api/negotiation/__init__.py",
             "apps/api/negotiation/catalog_pricing.py", "mcp_server/__init__.py",
             "mcp_server/http_server.py", "mcp_server/server.py", "mcp_server/store.py",
             "mcp_server/proof.py", "mcp_server/storefront.py"]
    files.extend(p.relative_to(ROOT) for p in (ROOT / "apps/api/gateway").glob("*.py"))
    for rel in files:
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target / rel)
    (target / "api").mkdir()
    for rel in ("api/index.py", "vercel.json", "requirements.txt"):
        shutil.copyfile(Path(__file__).parent / rel, target / rel)
    page = landing(args.host, True)
    if args.collection:
        from collection import collection, embed
        page = embed(page, collection())
    (target / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
