# Check a shopping list against a live store

From the repository root with Python 3.11 or newer, start the loopback server.

```sh
python -c "from mcp_server.http_server import run; run(port=8765, sandbox=True)"
```

Open [Shop](http://127.0.0.1:8765/#shop). Choose boAt Lifestyle or Bombay Shaving Company, type a product and set your budget in rupees. Search contacts that store. Pick a variant, add it and check current prices. Clear the basket to switch stores.

The link opens a [Shopify cart permalink](https://shopify.dev/docs/apps/build/checkout/create-cart-permalinks) at the merchant. It may replace an existing cart. Check the final products, quantities, price, taxes and shipping there. Never assume a cart link reserves stock. No affiliation with these retailers is implied.

## Use an assistant

Open **Basket → Use an AI shopping list** after searching. Copy the options, add your preferences in your assistant and paste its JSON reply back. Copying shares the option details and budget with your clipboard. You decide whether to give this to another service. Review the returned products before opening the store.

## Integrate with Python

Run the following from the checkout while the server is running. It reads a public catalog and rechecks one available variant. Your agent can supply the list of variant IDs and quantities. It should never supply a price or merchant URL.

```python
import json
from urllib.request import Request, urlopen


def query(**fields):
    request = Request(
        "http://127.0.0.1:8765/storefront",
        data=json.dumps({"store": "boat", **fields}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=15) as response:
        return json.load(response)


options = query(term="Smartwatch")["products"]
if not options:
    raise SystemExit("No matches")
items = [{"sku": options[0][0]["sku"], "qty": 1}]
quote = query(items=items)
print(json.dumps(items))
print(quote["variants"][0]["name"], quote["subtotal"], "paise")
```

The store keys are `boat` and `bombay`. The service uses [tokenless Storefront API access](https://shopify.dev/docs/api/storefront/latest) and reads up to ten products with up to ten variants each. Search is partial. Results exclude unavailable variants, mandatory subscriptions and non-INR prices. The check accepts at most ten unique variant IDs with quantities from one to ten. A variant being available does not guarantee enough units for the requested quantity.

## Boundaries

The Shop tab queries live stores through SELLABLE. Search terms and selected variant IDs reach the store. Product photos may load from Shopify's CDN. Avoid customer information in searches. The UI budget applies to the merchandise subtotal. It is a planning aid and cannot constrain a merchant's checkout. Links expire in the UI after a minute. An already copied URL can still work.

The Sandbox tab and MCP checkout remain a separate simulated environment. No money movement, stock mutation or paid order is available through the storefront endpoint.
