"""Read-only Shopify discovery. Never submit a cart, customer details or payment."""
import base64
import json
import re
from decimal import Decimal
from typing import Any
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

STORES = {"boat": "www.boat-lifestyle.com", "bombay": "www.bombayshavingcompany.com"}
PREFIX = "gid://shopify/ProductVariant/"
FIELDS = """
id title availableForSale price { amount currencyCode }
image { url(transform:{maxWidth:360}) }
product { title handle requiresSellingPlan }
"""
SEARCH = """
query Find($query:String!) {
  products(first:10, sortKey:RELEVANCE, query:$query) {
    nodes { variants(first:10) { nodes { __FIELDS__ } } }
  }
}
""".replace("__FIELDS__", FIELDS)
CHECK = """
query Check($ids:[ID!]!) {
  nodes(ids:$ids) { ... on ProductVariant { __FIELDS__ } }
}
""".replace("__FIELDS__", FIELDS)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class StoreUnavailable(Exception):
    pass


def fetch(store: str, query: str, variables: dict[str, Any]) -> Any:
    url = f"https://{STORES[store]}/api/2026-04/graphql.json"
    req = Request(url, json.dumps({"query": query, "variables": variables}).encode(),
                  {"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(NoRedirect).open(req, timeout=9) as response:
            body = json.loads(response.read(750_000))
        if body.get("errors") or not body.get("data"):
            raise StoreUnavailable()
        return body["data"]
    except (URLError, OSError, ValueError) as exc:
        raise StoreUnavailable() from exc


def variant(row: dict[str, Any]) -> dict[str, Any] | None:
    if not row or row["availableForSale"] is not True or row["product"]["requiresSellingPlan"] is not False:
        return None
    if row["price"]["currencyCode"] != "INR":
        return None
    amount = row["price"]["amount"]
    if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", amount):
        return None
    paise = int(Decimal(amount) * 100)
    if not paise or not re.fullmatch(PREFIX + r"[1-9][0-9]{0,18}", row["id"]):
        return None
    image = (row.get("image") or {}).get("url", "")
    return {"sku": row["id"][len(PREFIX):], "name": row["product"]["title"],
            "option": row["title"], "paise": paise, "handle": row["product"]["handle"],
            "image": image if image.startswith("https://cdn.shopify.com/") else ""}


def thumbnail(url: str) -> dict[str, str]:
    # Only these two stores' resized Shopify images. No redirects, SVG or user hosts.
    if not isinstance(url, str) or not re.fullmatch(
        r"https://cdn\.shopify\.com/s/files/1/(?:0057/8938/4802|0459/6563/9834)/"
        r"(?:products|files)/[A-Za-z0-9_.%+-]{1,220}_360x\.(?:jpg|jpeg|webp|png)(?:\?v=[0-9]+)?",
        url, re.I,
    ):
        raise ValueError("Unsupported thumbnail.")
    try:
        with build_opener(NoRedirect).open(url, timeout=6) as response:
            mime = response.headers.get_content_type()
            data = response.read(350001)
            if mime not in {"image/jpeg", "image/png", "image/webp"} or len(data) > 350000:
                raise StoreUnavailable()
            return {"thumbnail": f"data:{mime};base64," + base64.b64encode(data).decode("ascii")}
    except (URLError, OSError) as exc:
        raise StoreUnavailable() from exc


def lookup(payload: Any) -> Any:
    if isinstance(payload, dict) and set(payload) == {"thumbnail"}:
        return thumbnail(payload["thumbnail"])
    if not isinstance(payload, dict) or not isinstance(payload.get("store"), str):
        raise ValueError("Select a store.")
    store = payload["store"]
    if store not in STORES:
        raise ValueError("Unsupported store.")
    if set(payload) == {"store", "term"}:
        term = payload["term"]
        if not isinstance(term, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 .+-]{0,63}", term):
            raise ValueError("Use a short product name or model number.")
        data = fetch(store, SEARCH, {"query": term + " available_for_sale:true"})
        products = []
        for product in data["products"]["nodes"]:
            options = [variant(v) for v in product["variants"]["nodes"]]
            if any(options):
                products.append([v for v in options if v])
        return {"products": products}

    items = payload.get("items")
    if set(payload) != {"store", "items"} or not isinstance(items, list) or not 1 <= len(items) <= 10:
        raise ValueError("Supply 1 to 10 different variants.")
    counts = {}
    for line in items:
        if (not isinstance(line, dict) or set(line) != {"sku", "qty"}
                or not isinstance(line["sku"], str) or not re.fullmatch(r"[1-9][0-9]{0,18}", line["sku"])
                or type(line["qty"]) is not int or not 1 <= line["qty"] <= 10 or line["sku"] in counts):
            raise ValueError("Use unique Shopify variant IDs and quantities from 1 to 10.")
        counts[line["sku"]] = line["qty"]
    rows = fetch(store, CHECK, {"ids": [PREFIX + sku for sku in counts]})["nodes"]
    chosen = [v for v in map(variant, rows) if v]
    if [v["sku"] for v in chosen] != list(counts):
        raise ValueError("A variant is unavailable. Search again or remove it from your basket.")
    subtotal = sum(v["paise"] * counts[v["sku"]] for v in chosen)
    return {"variants": chosen, "subtotal": subtotal}
