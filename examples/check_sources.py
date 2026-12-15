"""Offline provider contract tests. These fixtures never contact a live store."""
import unittest
from unittest.mock import patch

from mcp_server.sources import shopify, woo


class SourceContracts(unittest.TestCase):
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
            woo("https://example.invalid", "x", "y", lambda *_: ({"value": "USD"}, {}))


if __name__ == "__main__":
    unittest.main()
