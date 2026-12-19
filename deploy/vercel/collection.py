"""Build a dated, offline preview. Merchant handoff still requires a fresh quote."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from mcp_server.storefront import lookup, thumbnail

# Match model names rather than search positions. A disappearing listing must
# never silently put a different model in the carousel or the wrong category.
MODELS = {
    "boAt Rockerz Plus 440": "Headphones",
    "boAt Airdopes 71 Gen 2": "Earbuds",
    "boAt Storm Infinity Max": "Watches",
    "boAt Stone 358 Pro": "Speakers",
    "boAt Rockerz Plus 435": "Headphones",
    "boAt Airdopes Prime 701 ANC": "Earbuds",
    "boAt Ultima Ember 2": "Watches",
    "boAt Rockerz 551 ANC Pro": "Headphones",
}
FEATURES = ("boAt Rockerz Plus 440", "boAt Storm Infinity Max", "boAt Stone 358 Pro")


def collection():
    def search(term):
        return lookup({"store": "boat", "term": term})["products"]

    def photo(name):
        item = dict(found[name])
        item["category"] = MODELS[name]
        item["preview"] = thumbnail(item["image"])["thumbnail"]
        return item

    with ThreadPoolExecutor(max_workers=4) as pool:
        found = {}
        for groups in pool.map(search, ["Headphones", "Smartwatch", "Stone", "Airdopes"]):
            for group in groups:
                if group and group[0]["image"]:
                    item = group[0]
                    found.setdefault(item["name"].split("|")[0].strip(), item)
        items = list(pool.map(photo, [name for name in MODELS if name in found]))
    slides = [found[name]["sku"] for name in FEATURES if name in found]
    if not slides:
        raise ValueError("No featured models available. Review the collection or build without --collection.")
    date = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()
    return {"date": date, "items": items, "slides": slides}


def embed(page, data):
    marker = "const collection = null;"
    if page.count(marker) != 1:
        raise ValueError("Missing collection placeholder")
    safe = json.dumps(data, separators=(",", ":")).replace("<", r"\u003c")
    return page.replace(marker, f"const collection = {safe};")
