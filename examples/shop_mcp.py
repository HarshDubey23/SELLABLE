"""Compatibility wrapper. Prefer sellable-mcp --catalog products.csv."""

import sys

from mcp_server.server import main as _main
from mcp_server.server import read_catalog

__all__ = ["main", "read_catalog"]


def main() -> None:
    if len(sys.argv) < 2 or (len(sys.argv) > 2 and sys.argv[2] not in {"mission", "catalog"}):
        raise SystemExit("Usage: shop_mcp.py products.csv [mission ... | catalog ...]")
    sys.argv = [sys.argv[0], "--catalog", sys.argv[1], *sys.argv[2:]]
    _main()


if __name__ == "__main__":
    main()
