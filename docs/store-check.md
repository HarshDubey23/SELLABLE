# Check whether AI agents can buy from a store

Shoppers can now ask an assistant to find and buy things. The assistant talks to the store through an agent endpoint, not the web pages. When that path breaks, the storefront still looks fine and nothing shows up in analytics.

`sellable-mcp check` walks the path and tells you where it breaks. It needs no account, API key, app install or AI model.

```sh
uvx sellable-mcp@latest check www.your-store.com
```

It needs version 2.4.0 or newer, and 2.5.0 for WooCommerce. With pip: `python -m pip install --upgrade sellable-mcp`, then `sellable-mcp check www.your-store.com`.

The [website](https://sellable-mcp.vercel.app/) runs the same check with nothing to install. Use the command to search for a particular product, get JSON or run it every day.

## What it does

1. Reads the store's [UCP](https://ucp.dev/) profile at `/.well-known/ucp` and finds its agent endpoint.
2. Searches the catalog the way an agent does.
3. Puts one unit of up to three in-stock products in a throwaway cart, one at a time. The cart must accept each one at the price and currency search gave. Tax or a discount that the cart lists on its own line is not a mismatch.
4. Opens the product page of each product the cart accepted and compares its price with search. The page needs JSON-LD product data. The check skips a page that is on another host, can't be opened, shows another currency or doesn't make clear which variant a price belongs to.
5. Tries one sold-out variant. The cart must refuse it.

The check cancels each cart after inspecting it. The check never creates a checkout, never places an order and sends no buyer details beyond a country.

## Read the result

| Exit code | Meaning |
| --- | --- |
| 0 | No problems found in the completed checks |
| 1 | An agent would hit a problem. Each `FAIL` line says which product and what the store answered |
| 2 | The check could not run, so it says nothing about the store |

| Failure | What to look at |
| --- | --- |
| Search says in stock, the cart refused it | A bundle, free gift, promo or subscription item listed as an ordinary product, a deleted variant still in the catalog, or a market you do not sell to |
| The cart charges a different price or currency | Market pricing, automatic price rules or cart scripts that the catalog does not show |
| The product page shows a different price than search | A sale price or app that changes only one of the two, or product data in the theme that is out of date |
| Search says sold out, the cart accepted it | Inventory policy and catalog sync |
| The store sends agents to an address that does not work, or the cart does not work | The store's profile names an endpoint that is missing (HTTP 404) or crashes (HTTP 500). Look at the plugin or app that publishes it, and its error log |
| "Could not check" with HTTP 403 or 429 | A bot rule on your CDN is blocking agents, or you ran the check too often. Wait a few minutes and try once more |

Some refusals are deliberate, such as a gift that needs a minimum spend. The agent still promised it to a buyer, so consider hiding it from the agent catalog.

## Options

```sh
sellable-mcp check www.your-store.com --country GB     # where the buyer is, default US
sellable-mcp check www.your-store.com --country US --country GB   # several countries, one report each
sellable-mcp check www.your-store.com --query "mug"    # check specific products
sellable-mcp check www.your-store.com --json           # for scripts
sellable-mcp check www.your-store.com --markdown       # a table, for GitHub Actions
sellable-mcp check www.your-store.com --browser        # also inspect the cart's checkout page
```

`--browser` inspects the first accepted in-stock cart’s `continue_url` before cancellation. Install Playwright separately with `python -m pip install playwright` and `python -m playwright install chromium`. The normal check needs neither.

The browser check reads the cart without filling forms or clicking buttons. It permits only GET requests to public HTTPS destinations and checks each redirect before connecting. A missing link, blocked destination, browser error, bot challenge or unreadable cart produces a skip. A readable cart missing the expected product fails the check. The remaining products still get the usual price and availability checks.

Check every country you sell to. A store can pass for one and fail for another. With several countries, `--json` prints a list instead of one object.

The exit code is 0 when everything passed, 1 when an agent would hit a problem in any country, and 2 when there was no problem but a country could not be checked.

On 24 December 2026 we ran the check on 69 well-known stores for buyers in the US, the UK and India. In 11 of them the cart refused something that search had listed as in stock: 5 for a US buyer, 9 for a UK buyer and 8 for an Indian buyer. Abroad, the usual answer was "already sold out". We found no price or currency mismatch. We picked the stores by hand, so this is not a market estimate.

## Run it every morning

Add `.github/workflows/store-check.yml`. GitHub emails you when it fails, and the run's summary page shows the result as a table. If the check could not run, the reason is in the job log.

```yaml
name: Store check
on:
  schedule:
    - cron: "0 6 * * *"
  workflow_dispatch:
permissions: {}
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - run: pipx run sellable-mcp check www.your-store.com --country US --markdown >> "$GITHUB_STEP_SUMMARY"
```

## Limits

- It needs a UCP endpoint that offers product search and a cart, over MCP or REST. Shopify stores have one by default. In WooCommerce 11.4 or newer it is under **WooCommerce > Settings > AI tools**. On 25 December 2026 the check also completed on live Wix, Tiendanube and Salla stores.
- Some stores answer only agents they have approved, such as WooCommerce stores hosted on WordPress.com. The check then repeats the refusal and exits with 2.
- It samples three products. A pass is not proof that every product works.
- It stops at the cart. Checkout, payment, shipping and tax are not tested.
- It reads only the price data in a product page. It does not cover agents that click through your web pages.
- It identifies itself with Shopify's [public example agent profile](https://shopify.dev/docs/agents/get-started/profile).

Check stores you run or have a reason to test, and keep the frequency low. Got a result you think is wrong? [Report it](https://github.com/HarshDubey23/SELLABLE/issues/new?template=store_check.yml) with the output.
