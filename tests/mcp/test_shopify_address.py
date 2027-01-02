"""A shop address pasted from a browser names the same shop as the bare domain."""
import pytest

from mcp_server import sources


def _shopify_url_for(domain):
    seen = {}

    def fetch(url, headers, data):
        seen["url"] = url
        raise RuntimeError("stop after the first request")

    with pytest.raises(RuntimeError):
        sources.shopify(domain, token="shpat_test", fetch=fetch)
    return seen["url"]


@pytest.mark.parametrize("pasted", [
    "my-shop.myshopify.com",
    "https://my-shop.myshopify.com",
    "https://my-shop.myshopify.com/",
    "https://My-Shop.myshopify.com/",
    " my-shop.myshopify.com ",
    "HTTP://MY-SHOP.MYSHOPIFY.COM/",
])
def test_a_shop_address_copied_from_the_browser_names_the_same_shop(pasted):
    assert _shopify_url_for(pasted) == "https://my-shop.myshopify.com/admin/api/2026-10/graphql.json"


@pytest.mark.parametrize("pasted", [
    "evil.com/my-shop.myshopify.com",
    "my-shop.myshopify.com.evil.com",
    "my-shop.myshopify.com/admin",
    "my-shop.myshopify.com:443",
    "shop@my-shop.myshopify.com",
    "",
])
def test_any_other_address_is_still_refused(pasted):
    with pytest.raises(ValueError, match="Expected shop.myshopify.com"):
        sources.shopify(pasted, token="shpat_test", fetch=lambda *a: {})
