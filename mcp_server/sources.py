"""Read-only INR snapshots. No provider credentials are passed to MCP clients."""
import base64
import csv
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from decimal import Decimal, DecimalException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from apps.api.gateway.currency import currency_minor_digits, is_valid_currency


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, headers, data=None):
    req = Request(url, headers=headers, data=json.dumps(data).encode() if data else None)
    try:
        with build_opener(NoRedirect).open(req, timeout=20) as response:
            return json.load(response), response.headers
    except HTTPError as error:
        raise ValueError(f"Store returned HTTP {error.code}") from None


def safe_text(value, *secrets):
    """Keep provider error context useful without echoing credentials."""
    text = str(value or "")
    for secret in secrets:
        if secret:
            text = re.sub(re.escape(str(secret)), "[redacted]", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)\b(?:shpat_|shpss_|shpca_|ck_|cs_)[a-z0-9_-]+", "[redacted]", text)
    text = re.sub(r"(?i)\bBearer\s+[^\s,;]+", "Bearer [redacted]", text)
    text = re.sub(r"(?i)(\b(?:access[_-]?token|api[_-]?key|password|secret)\s*[:=]\s*)[^\s,;&]+",
                  r"\1[redacted]", text)
    return " ".join(text.split())[:200]


def add(products, sku, name, category, price, stock, label=None, secrets=(), currency=None):
    sku = str(sku or "").strip().upper()
    label = safe_text(label or sku or "product", *secrets)
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_.-]{0,79}", sku):
        raise ValueError(f"{label}: missing or invalid SKU")
    if sku in products:
        raise ValueError(f"{label}: duplicate SKU {safe_text(sku, *secrets)}")
    if type(stock) is not int or stock < 0:
        raise ValueError(f"{label}: expected tracked, nonnegative stock")
    if not all(isinstance(s, str) and s.strip() for s in (name, category)):
        raise ValueError(f"{label}: name and category required")
    ccy = "INR" if currency is None else currency
    if not is_valid_currency(ccy):
        raise ValueError(f"{label}: unsupported currency {safe_text(ccy, *secrets)!r}")
    digits = currency_minor_digits(ccy)
    scale = 10**digits
    try:
        amount = Decimal(str(price)) * scale
        if not amount.is_finite() or not 0 < amount < 10**12 or amount != int(amount):
            raise ValueError(f"{label}: expected positive {ccy} with at most {digits} decimals")
    except DecimalException:
        raise ValueError(f"{label}: invalid price") from None
    entry = dict(name=name.strip(), category=category.strip(), stock=stock,
                 price_paise=int(amount), floor_paise=int(amount), ceiling_paise=int(amount))
    if currency is not None and ccy != "INR":
        entry["currency"] = ccy
    products[sku] = entry


# Accepts plain digits, international 3-digit grouping (129,999), or Indian grouping (1,29,999),
# with an optional leading ₹ and decimal fraction. Misplaced commas (1,2 / 12,99 / 1,299,00) fail.
# A grouped number cannot start with 0, so a decimal comma such as 0,500 is not read as 500.
_CSV_INR_RE = re.compile(
    r"^(?:₹\s*)?(?P<num>(?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]?(?:,[0-9]{2})*,[0-9]{3})(?:\.[0-9]+)?)$"
)


def _parse_csv_price_inr(raw_price: str, label: str) -> str:
    if "," not in raw_price and "₹" not in raw_price:
        return raw_price  # add() checks plain numbers
    match = _CSV_INR_RE.fullmatch(raw_price)
    if not match:
        raise ValueError(f"{label}: invalid price")
    return match.group("num").replace(",", "")


def _add_or_collect(errors, *args, **kwargs):
    try:
        add(*args, **kwargs)
    except ValueError as exc:
        if errors is None:
            raise
        errors.append(str(exc))


def check_csv_path(path):
    target = Path(path)
    if not target.exists():
        raise ValueError(f"CSV file not found: {path}")
    if target.is_dir():
        raise ValueError(f"CSV path must be a file, but {path} is a folder")


def local(path, errors=None, data=None):
    if data is None:
        check_csv_path(path)
    products = {}
    try:
        stream = io.StringIO(data.decode("utf-8-sig"), newline="") if data is not None else None
        if stream is None:
            stream = open(path, encoding="utf-8-sig", newline="")
        with stream as f:
            reader = csv.DictReader(f, strict=True)
            try:
                if not reader.fieldnames:
                    raise ValueError("CSV is empty")
                reader.fieldnames = [name.strip().lower() for name in reader.fieldnames]
                fieldnames = set(reader.fieldnames)
                named = [name for name in reader.fieldnames if name]  # spreadsheets add blank columns
                if len(set(named)) != len(named):
                    raise ValueError("CSV contains duplicate column names")
                if "price_paise" in fieldnames and "price_inr" in fieldnames:
                    raise ValueError("CSV cannot include both price_paise and price_inr columns; choose one")
                required = {"sku", "name", "category", "stock"}
                missing = required - fieldnames
                if missing:
                    raise ValueError(f"CSV is missing column: {sorted(missing)[0]}")
                if "price_paise" not in fieldnames and "price_inr" not in fieldnames:
                    raise ValueError("CSV is missing column: price_paise (or price_inr)")
                use_inr = "price_inr" in fieldnames
                for row in reader:
                    label = f"row {reader.line_num}"
                    try:
                        if None in row:
                            raise ValueError(f"{label}: too many CSV cells")

                        raw_stock = (row["stock"] or "").strip()
                        if not re.fullmatch(r"[0-9]{1,12}", raw_stock):
                            raise ValueError(
                                f"{label}: stock must be a whole number, got {safe_text(raw_stock)!r}"
                            )
                        price_column = "price_inr" if use_inr else "price_paise"
                        price_label = f"{label}: {price_column}"
                        raw_price = (row[price_column] or "").strip()
                        if use_inr:
                            if not raw_price:
                                raise ValueError(f"{price_label}: missing price")
                            price = _parse_csv_price_inr(raw_price, price_label)
                        else:
                            if not re.fullmatch(r"[0-9]{1,12}", raw_price):
                                raise ValueError(
                                    f"{price_label} must be a whole number, got {safe_text(raw_price)!r}"
                                )
                            price = Decimal(raw_price) / 100
                        try:
                            amount = Decimal(str(price)) * 100
                            if not amount.is_finite() or not 0 < amount < 10**12 or amount != int(amount):
                                raise ValueError(f"{price_label}: expected positive INR with at most two decimals")
                        except DecimalException:
                            raise ValueError(f"{price_label}: invalid price") from None
                        add(products, row["sku"], row["name"], row["category"], price, int(raw_stock), label=label)
                    except ValueError as exc:
                        if errors is None:
                            raise
                        errors.append(str(exc))
            except csv.Error as exc:
                row_num = reader.line_num + 1
                if "unexpected end of data" in str(exc).lower():
                    raise ValueError(f"row {row_num}: CSV quotes are not closed") from exc
                raise ValueError(f"row {row_num}: invalid CSV quoting ({safe_text(exc)})") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(
            "CSV file is not saved as UTF-8. Save the file again as UTF-8 "
            '(for example, choose "CSV UTF-8" when exporting) and try again.'
        ) from exc
    return products


QUERY = """query Snapshot($after: String) {
  shop { currencyCode plan { partnerDevelopment } }
  productVariants(first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { sku displayName price inventoryQuantity inventoryItem { tracked }
            product { status productType } }
  }
}"""


def cli_query(domain, data):
    """Use a pre-authorized Shopify CLI without retrieving its stored credentials."""
    with tempfile.TemporaryDirectory() as tmp:
        query, variables = Path(tmp) / "snapshot.graphql", Path(tmp) / "page.json"
        query.write_text(data["query"], encoding="utf-8")
        variables.write_text(json.dumps(data["variables"]), encoding="utf-8")
        args = [shutil.which("shopify") or "shopify", "store", "execute", "--no-input", "--json", "--store", domain,
                "--version", "2026-10", "--query-file", str(query), "--variable-file", str(variables)]
        try:
            result = subprocess.run(args, capture_output=True, timeout=90, check=True)
        except subprocess.TimeoutExpired:
            raise ValueError("Shopify CLI timed out after 90 seconds") from None
        except subprocess.CalledProcessError as error:
            output = error.stderr or error.stdout or b""
            if isinstance(output, bytes):
                output = output.decode("utf-8", "replace")
            detail = safe_text(output)
            raise ValueError("Shopify CLI failed" + (f": {detail}" if detail
                                                     else f" (exit status {error.returncode})")) from None
        except OSError as error:
            raise ValueError(f"Shopify CLI could not run: {safe_text(error)}") from None
        return json.loads(result.stdout)


def shopify(domain, token=None, fetch=request, errors=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myshopify\.com", domain):
        raise ValueError("Expected shop.myshopify.com")
    url = f"https://{domain}/admin/api/2026-10/graphql.json"
    headers = {"X-Shopify-Access-Token": token, "Content-Type": "application/json"}
    products = {}
    cursor = None
    seen = set()
    while True:
        data = {"query": QUERY, "variables": {"after": cursor}}
        if token:
            result, _ = fetch(url, headers, data)
        else:
            result = cli_query(domain, data)
        if result.get("errors"):
            first = result["errors"][0]
            message = first.get("message", "") if isinstance(first, dict) else first
            detail = safe_text(message, token)
            raise ValueError(f"Shopify GraphQL error: {detail or 'check scopes and API version'}")
        data = result["data"]
        shop = data["shop"]
        shop_currency = shop.get("currencyCode")
        if not shop["plan"]["partnerDevelopment"]:
            raise ValueError("Requires a Shopify development store")
        if not is_valid_currency(shop_currency):
            raise ValueError(f"Unsupported Shopify store currency: {safe_text(shop_currency, token)!r}")
        page = data["productVariants"]
        for v in page["nodes"]:
            if v["product"]["status"] != "ACTIVE":
                continue
            label = safe_text(f"Shopify product {v.get('displayName') or v.get('sku') or 'unknown'}", token)
            if not v["inventoryItem"]["tracked"]:
                msg = f"{label}: enable Shopify inventory tracking"
                if errors is None:
                    raise ValueError(msg)
                errors.append(msg)
                continue
            _add_or_collect(
                errors, products, v["sku"], v["displayName"], v["product"]["productType"],
                v["price"], v["inventoryQuantity"], label=label, secrets=(token,),
                currency=shop_currency)
        if not page["pageInfo"]["hasNextPage"]:
            return products
        cursor = page["pageInfo"]["endCursor"]
        if not cursor or cursor in seen:
            raise ValueError("Shopify cursor stalled")
        seen.add(cursor)


def woo(site, key, secret, fetch=request, errors=None):
    parsed = urlsplit(site)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError("Expected HTTPS WooCommerce site URL")
    base = site.rstrip("/") + "/wp-json/wc/v3/"
    auth = base64.b64encode(f"{key}:{secret}".encode()).decode()
    headers = {"Authorization": "Basic " + auth}
    currency_resp, _ = fetch(base + "settings/general/woocommerce_currency", headers)
    store_currency = currency_resp.get("value") if isinstance(currency_resp, dict) else None
    if not is_valid_currency(store_currency):
        raise ValueError(f"Unsupported WooCommerce store currency: {safe_text(store_currency, key, secret)!r}")
    products = {}
    page = 1
    while True:
        rows, meta = fetch(base + f"products?status=publish&per_page=100&page={page}", headers)
        for row in rows:
            label = safe_text(f"woo product '{row.get('name') or 'unknown'}' (id {row.get('id') or 'unknown'})",
                              key, secret)
            if row["type"] != "simple":
                msg = f"{label} is a {safe_text(row['type'], key, secret)} product; use a simple product"
                if errors is None:
                    raise ValueError(msg)
                errors.append(msg)
                continue
            if row["manage_stock"] is not True or len(row["categories"]) != 1:
                msg = f"{label}: use a tracked product with exactly one category"
                if errors is None:
                    raise ValueError(msg)
                errors.append(msg)
                continue
            _add_or_collect(errors, products, row["sku"], row["name"], row["categories"][0]["slug"],
                            row["price"], row["stock_quantity"] if row["stock_status"] == "instock" else 0,
                            label=label, secrets=(key, secret), currency=store_currency)
        raw_total = None
        if meta is not None:
            for k, v in meta.items():
                if str(k).lower() == "x-wp-totalpages":
                    raw_total = v
                    break
        try:
            total_pages = int(raw_total) if raw_total is not None else 1
        except (TypeError, ValueError):
            raise ValueError("Invalid X-WP-TotalPages header from WooCommerce") from None
        if page >= total_pages:
            return products
        page += 1


def load(source, location, errors=None):
    if source == "shopify":
        result = shopify(location, os.environ.get("SHOPIFY_ACCESS_TOKEN"), errors=errors)
    elif source == "woo":
        if not os.environ.get("WC_KEY") or not os.environ.get("WC_SECRET"):
            raise ValueError("WC_KEY and WC_SECRET must be set for woo")
        result = woo(location, os.environ["WC_KEY"], os.environ["WC_SECRET"], errors=errors)
    elif source == "csv":
        result = local(location, errors=errors)
    else:
        raise ValueError("Unknown source")
    if not result and not errors:
        raise ValueError("No sellable products")
    return result
