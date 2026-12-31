"""Launch a private stdio server or sign a mission with a local INR CSV snapshot."""
import csv
import hashlib
import io
import os
import re
import sys
from pathlib import Path


def read_catalog(data: bytes) -> dict:
    rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)
    products = {}
    required = {"sku", "name", "category", "price_paise", "stock"}
    fieldnames = set(rows.fieldnames or [])
    missing = required - fieldnames

    if missing:
        raise ValueError(f"CSV is missing column: {sorted(missing)[0]}")
    
    for row in rows:
        if None in row or any(
            not value or not value.strip()
            for key, value in row.items()
            if key in required
        ):
            raise ValueError(f"missing or extra field at row {rows.line_num}")
        sku = row["sku"].strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{0,79}", sku) or sku in products:
            raise ValueError(f"invalid or duplicate SKU at row {rows.line_num}")
        if not all(re.fullmatch(r"[0-9]{1,12}", row[k]) for k in ("price_paise", "stock")):
            raise ValueError(f"expected unsigned integers at row {rows.line_num}")
        if int(row["price_paise"]) == 0:
            raise ValueError(f"zero price at row {rows.line_num}")
        products[sku] = dict(name=row["name"].strip(), category=row["category"].strip(),
                               price_paise=int(row["price_paise"]), stock=int(row["stock"]),
                               floor_paise=int(row["price_paise"]), ceiling_paise=int(row["price_paise"]))
    if not products:
        raise ValueError("empty catalog")
    return products


def main():
    if len(sys.argv) < 2 or (len(sys.argv) > 2 and sys.argv[2] not in {"mission", "catalog"}):
        raise SystemExit("Usage: shop_mcp.py products.csv [mission ... | catalog ...]")
    path = Path(sys.argv.pop(1)).resolve()
    data = path.read_bytes()
    products = read_catalog(data)
    # Scope orders, approvals and signing keys to the exact file and its contents.
    digest = hashlib.sha256(os.fsencode(path) + b"\0" + data).hexdigest()
    base = Path(os.environ.get("SELLABLE_HOME") or Path.home() / ".sellable")
    os.environ["SELLABLE_HOME"] = str(base / "snapshots" / digest)
    from apps.api import products as source

    # Both the CLI and the stdio server import this object in this dedicated process.
    source.CATALOG.clear()
    source.CATALOG.update(products)
    from mcp_server.server import main as start

    start()


if __name__ == "__main__":
    main()
