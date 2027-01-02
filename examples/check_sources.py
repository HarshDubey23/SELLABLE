"""Offline provider contract tests. These fixtures never contact a live store."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp_server.sources import local, shopify, woo


class SourceContracts(unittest.TestCase):
    def test_csv_duplicate_identifies_row_and_sku(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.csv"
            path.write_text("sku,name,category,price_paise,stock\nA1,One,books,100,2\na1,Two,books,100,2\n",
                            encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "row 3: duplicate SKU A1"):
                local(path)

    def test_woo_invalid_product_identifies_name_and_id(self):
        def fetch(url, headers):
            if "settings/" in url:
                return {"value": "INR"}, {}
            return [{"id": 42, "name": "Blue ink", "type": "variable", "manage_stock": True,
                     "categories": [{"slug": "office"}]}], {"X-WP-TotalPages": "1"}

        with self.assertRaisesRegex(ValueError, r"woo product 'Blue ink' \(id 42\) is a variable product"):
            woo("https://example.invalid", "fixture-key", "fixture-secret", fetch)

    def test_shopify_error_preserves_context_without_credentials(self):
        response = {"errors": [{"message": "Access denied shpat_fixture123 api_key=private " + "x" * 250}]}
        with self.assertRaises(ValueError) as raised:
            shopify("fixture.myshopify.com", "shpat_fixture123", lambda *_: (response, {}))
        message = str(raised.exception)
        self.assertIn("Shopify GraphQL error: Access denied", message)
        self.assertNotIn("shpat_fixture123", message)
        self.assertNotIn("private", message)
        self.assertLessEqual(len(message.removeprefix("Shopify GraphQL error: ")), 200)

    def test_shopify_pages_and_exact_price(self):
        def fetch(url, headers, data):
            self.assertTrue(url.endswith("/admin/api/2026-10/graphql.json"))
            self.assertEqual(headers["X-Shopify-Access-Token"], "fixture")
            cursor = data["variables"]["after"]
            variant = dict(sku="A" if not cursor else "B", displayName="Grid book",
                           inventoryQuantity=2, price="200.09", inventoryItem={"tracked": True},
                           product={"status": "ACTIVE", "productType": "office"})
            page = dict(pageInfo={"hasNextPage": not cursor, "endCursor": "next"}, nodes=[variant])
            return {"data": {"shop": {"currencyCode": "INR", "plan": {"partnerDevelopment": True}},
                             "productVariants": page}}, {}

        catalog = shopify("fixture.myshopify.com", "fixture", fetch)
        self.assertEqual(list(catalog), ["A", "B"])
        self.assertEqual(catalog["B"]["price_paise"], 20009)
        with patch("mcp_server.sources.cli_query", side_effect=lambda domain, data: fetch(
                "/admin/api/2026-10/graphql.json", {"X-Shopify-Access-Token": "fixture"}, data)[0]):
            self.assertEqual(shopify("fixture.myshopify.com"), catalog)

    def test_shopify_rejects_live_store_and_partial_errors(self):
        for response in [{"data": {"shop": {"currencyCode": "INR", "plan": {"partnerDevelopment": False}}}},
                         {"errors": [{"message": "forbidden"}]}]:
            with self.assertRaises(ValueError):
                shopify("fixture.myshopify.com", "fixture", lambda *_, result=response: (result, {}))
        with self.assertRaises(ValueError):
            shopify("fixture.myshopify.com.example.com", "fixture")

    def test_woo_price_stock_and_currency(self):
        row = dict(type="simple", sku="NOTE", name="Notebook", categories=[{"slug": "office"}],
                   price="3.41", stock_status="instock", manage_stock=True, stock_quantity=8)

        def fetch(url, headers):
            if "settings/" in url:
                return {"value": "INR"}, {}
            return [row], {"X-WP-TotalPages": "1"}

        def load():
            return woo("https://example.invalid", "x", "y", fetch)
        self.assertEqual(load()["NOTE"]["price_paise"], 341)
        row["stock_status"] = "outofstock"
        self.assertEqual(load()["NOTE"]["stock"], 0)
        row["price"] = "0.001"
        with self.assertRaises(ValueError):
            load()
        with self.assertRaises(ValueError):
            woo("https://example.invalid", "x", "y", lambda *_: ({"value": "ZZZ"}, {}))

    def test_woo_handles_lowercase_missing_and_invalid_total_pages_header(self):
        row = dict(type="simple", sku="PEN", name="Pen", categories=[{"slug": "office"}],
                   price="5.00", stock_status="instock", manage_stock=True, stock_quantity=4)

        def fetch_lower(url, headers):
            if "settings/" in url:
                return {"value": "INR"}, {}
            return [row], {"x-wp-totalpages": "1"}

        self.assertEqual(woo("https://example.invalid", "x", "y", fetch_lower)["PEN"]["price_paise"], 500)

        def fetch_missing(url, headers):
            if "settings/" in url:
                return {"value": "INR"}, {}
            return [row], {}

        self.assertEqual(woo("https://example.invalid", "x", "y", fetch_missing)["PEN"]["price_paise"], 500)

        def fetch_invalid(url, headers):
            if "settings/" in url:
                return {"value": "INR"}, {}
            return [row], {"X-WP-TotalPages": "not-a-number"}

        with self.assertRaisesRegex(ValueError, "X-WP-TotalPages"):
            woo("https://example.invalid", "x", "y", fetch_invalid)


if __name__ == "__main__":
    unittest.main()
