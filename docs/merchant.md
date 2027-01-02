# Private merchant workspace

For a quick single-cart check without a service or tokens, [open Cart Lab](https://sellable-mcp.vercel.app/#cart). The [replay guide](cart-lab.md) explains how to turn a browser result into a regression test.

Test a purchasing assistant with a snapshot from your store. A proposal that passes policy is **pending** until an operator reviews the exact basket. The agent then calls `place_order`. The resulting order exists only in local SQLite. The provider is simulated even when the result says `PAID`.

Use this for evaluation with one trusted operator and one agent, on one host. There is no merchant checkout, payment capture, stock write-back or continuous inventory sync. Never expose this service on a public interface. Keep signing keys, provider credentials, database files and reviewer access out of the agent's account. An agent with shell access to the operator's machine could bypass that separation.

## Start with a private CSV

Use a Python 3.12 virtual environment. The merchant service is included from version 2.2.0. From the repository root in PowerShell, run the following commands. For a package-only setup use `python -m pip install --upgrade sellable-mcp` instead of the first line and supply your own CSV path. CSV files require `sku`, `name`, `category`, `stock`, and one price column: either `price_paise` (integer paise, digits only) or `price_inr` (rupees with at most two decimals, optional leading `₹`, and optional Indian or international comma grouping such as `1,299`, `1,29,999`, or `₹1,299.00`) — not both.

```powershell
python -m pip install .
$env:SELLABLE_AGENT_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:SELLABLE_REVIEW_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(32))"
$env:SELLABLE_REVIEW_TOKEN | Set-Clipboard
sellable-merchant csv examples/shop.csv --data "$HOME/.sellable/office" --budget 1000 --allow office --forbid electronics
```

On Linux, macOS or WSL, use bash or zsh instead of PowerShell:

```sh
python -m pip install .
export SELLABLE_AGENT_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export SELLABLE_REVIEW_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
sellable-merchant csv examples/shop.csv --data "$HOME/.sellable/office" --budget 1000 --allow office --forbid electronics
```

Print the reviewer token only in your own terminal and paste it into the dashboard, then clear it from the terminal scrollback if you can. Give the agent process **only** the agent token.

Open [the local dashboard](http://127.0.0.1:8795/) and paste the reviewer token. Clear the clipboard immediately afterwards. For other shells, set the same two variables using separate randomly generated secrets and launch the same command. Give the agent process **only** the agent token. Do not start the agent as a child of a shell containing reviewer or store secrets.

Use `http://127.0.0.1:8795/mcp` with Streamable HTTP and an `Authorization: Bearer <agent token>` header. The endpoint is stateless at the transport layer. Your merchant state persists across restarts. In the dashboard, choose **Refresh** after each proposal, verify SKU, quantity, amount, mission and expiry, then approve once or deny. Approval alone never executes an order.

## Import a store

Stop the CSV service before reusing its port. Replace categories with the exact category names from your store. The importer reads a snapshot at startup. It rejects other currencies and ambiguous prices. SKUs must be unique after uppercasing. Only locally configured operators can select a URL.

### Shopify development store

Use a dedicated INR development store with active, tracked variants. Set a unique SKU and a product type for each. Product type becomes the category. The connector reads [Shopify Admin GraphQL variants](https://shopify.dev/docs/api/admin-graphql/latest/queries/productVariants), follows cursors and checks [partnerDevelopment](https://shopify.dev/docs/api/admin-graphql/latest/objects/ShopPlan). It uses aggregate inventory and API version 2026-10.

Supply `SHOPIFY_ACCESS_TOKEN` for that store or authorize the installed [Shopify CLI](https://shopify.dev/docs/api/shopify-cli/store) with `shopify store auth --store SHOP.myshopify.com --scopes read_products,read_inventory`. CLI mode uses the stored authorization. No mutation flag is passed.

```sh
sellable-merchant shopify SHOP.myshopify.com --data ~/.sellable/shopify-test --budget 1000 --allow office --forbid electronics
```

### WooCommerce

Provide a read-only [WooCommerce REST API key](https://developer.woocommerce.com/docs/apis/rest-api/) via `WC_KEY` and `WC_SECRET` in the operator environment. The associated account needs access to the currency setting and products. Use HTTPS, pretty permalinks, INR, published simple products, exactly one category per product, managed stock and unique SKUs. Categories are slugs. Out-of-stock products get zero availability.

```sh
sellable-merchant woo https://shop.example.org --data ~/.sellable/woo-test --budget 1000 --allow office --forbid electronics
```

Both importers stop on invalid published items rather than silently importing incorrect prices. A changed catalog, budget, lifetime or scope requires a new data directory and a new evaluation. Do not use this as persistent accounting across snapshots. Each directory starts its own mission and spend counter. 

## Python client

From a separate agent environment with the checkout installed and just the agent token:

```python
import os
from mcp_server.client import Client

client = Client(os.environ["SELLABLE_AGENT_TOKEN"])
mission = client.missions()[0]
print(client.search("notebook"))
proposal = client.propose(mission["mission_id"], "PAD-21", 1)
print(proposal)
if proposal["decision"] == "PENDING":
    input("Wait for dashboard review, then press Enter ")
    print(client.place(proposal["approval_id"]))
    print(client.orders(), client.audit())
```

If the reply to `propose` was lost, don't propose the basket again. Its approval
may still hold budget. `approvals` lists the ones not used or expired yet, so you
can find it by its basket and pass its `approval_id` to `place`:

```python
for approval in client.approvals(mission["mission_id"]):
    print(approval["approval_id"], approval["decision"], approval["items"], approval["amount"])
```

`AsyncClient` has the same method, and the TypeScript client has `approvals(missionId)`.

To walk the whole catalog instead of one page, `iter_products` fetches each
page only as you advance, keeps the same filters on every page, and stops at
the last page. Breaking out early makes no further request:

```python
for product in client.iter_products("notebook", category="stationery", max_results=2):
    print(product["sku"])
```

The async client has the matching helper:

```python
from mcp_server.client import AsyncClient

async_client = AsyncClient(os.environ["SELLABLE_AGENT_TOKEN"])
async for product in async_client.iter_products("notebook", max_results=2):
    print(product["sku"])
```

## TypeScript client

Use Node 22, with the agent token in its server environment. Build with `cd sdk/typescript`, `npm ci --ignore-scripts` and `npm run build`. Run this as an ES module from that directory. The client ships in the repository with TypeScript declarations generated on build.

```ts
import { Sellable } from "./dist/index.js";
const client = await Sellable.connect(process.env.SELLABLE_AGENT_TOKEN!);
const [mission] = await client.missions();
const result = await client.propose(mission.mission_id, "PAD-21", 1);
console.log(result);
// After review, call client.place(result.approval_id) for a pending proposal.
```

## Frameworks

Install the optional packages with `python -m pip install -r sdk/frameworks.txt`. Given the Python client above, use one of these tool lists in your agent constructor. The adapters expose missions, search, propose, place and orders. They do not expose a review tool.

```python
from mcp_server.frameworks import tools

langchain_tools = tools(client, "langchain")
crew_tools = tools(client, "crewai")
openai_tools = tools(client, "openai")
```

The wrappers use [LangChain tools](https://docs.langchain.com/oss/python/langchain/tools), [CrewAI tools](https://docs.crewai.com/en/learn/create-custom-tools) and [OpenAI Agents function tools](https://openai.github.io/openai-agents-python/tools/). The acceptance test invokes the native interfaces directly, without a model or provider billing. A model can see product names and tool results. Use only data appropriate for that provider.

## Verify and recover

From the repository root after the optional installs and TypeScript build:

```sh
python examples/check_sources.py
python examples/merchant_check.py --frameworks --typescript
```

The first command tests provider contracts with fixtures. The second starts a temporary service, attempts self-approval, tests denial and approval, races two submissions, checks the recorded balance and restarts against the same database. To repeat against your own test store, seed the three [sample products](../examples/shop.csv) and pass `--source woo --location https://your-test-shop.example` or `--source shopify --location SHOP.myshopify.com`. The tests exercise only the simulated provider.

The service uses a SQLite write transaction for each request. It stores mission, approval, order and gateway records plus hash-chained audit entries in `merchant.sqlite3`. The signing key lives alongside it. Protect and back up the directory together while stopped. The default mission lasts 24 hours. Use `--hours` for a different initial lifetime. Approvals expire after ten minutes. If a response is lost, read the orders and audit before taking another action. The service is for small snapshots and a single merchant, with no user roles beyond the two bearer tokens.

Restarting with the same data directory after the mission lifetime has ended fails at startup and names the expiry time. `--hours` sets only the initial lifetime and cannot extend a signed mission; use a new private data directory for a new evaluation.
