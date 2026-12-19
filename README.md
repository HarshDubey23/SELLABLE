# SELLABLE

**Test your AI shopping agent before it touches money.**

SELLABLE is an open-source MCP server and GitHub Action for teams building shopping agents. Your agent may only propose SKUs and quantities. SELLABLE prices the basket from your own catalog, checks it against the budget and rules the user signed, binds a single-use approval to that exact basket and records every decision in a tamper-evident audit log. Orders are simulated: nothing is charged.

It answers the questions you should ask before an agent goes near checkout. Can a prompt-injected product listing make it overspend? Does a retried checkout order twice? Can it buy from a category the user ruled out? Does a change to your agent alter what it would buy?

[Try it in one minute](#try-it-in-one-minute) · [Add to CI](docs/cart-lab.md#run-on-pull-requests) · [Open playground](https://sellable-mcp.vercel.app/#studio) · [Protocol support](docs/engineering/PROTOCOL_POSITION.md) · [PyPI](https://pypi.org/project/sellable-mcp/) · [Contribute](CONTRIBUTING.md)

[![CI](https://github.com/HarshDubey23/SELLABLE/actions/workflows/ci.yml/badge.svg)](https://github.com/HarshDubey23/SELLABLE/actions/workflows/ci.yml)
[![Cart replay](https://github.com/HarshDubey23/SELLABLE/actions/workflows/cart.yml/badge.svg)](https://github.com/HarshDubey23/SELLABLE/actions/workflows/cart.yml)
[![Merchant integration](https://github.com/HarshDubey23/SELLABLE/actions/workflows/merchant.yml/badge.svg)](https://github.com/HarshDubey23/SELLABLE/actions/workflows/merchant.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![mcptry](https://mcptry.com/badge/io.github.HarshDubey23/sellable)](https://mcptry.com/servers/io.github.HarshDubey23/sellable)

[![Find and fix an over-budget order and export the review](docs/assets/cart-replay.gif)](https://sellable-mcp.vercel.app/#studio)

## Try it in one minute

**हिंदी में पढ़ें:** [Hindi Quickstart](docs/hi/QUICKSTART.md) · [Troubleshoot setup](docs/troubleshooting.md)

No install, against the hosted sandbox:

```sh
curl -sS -X POST https://sellable-mcp.vercel.app/proof
```

On your machine with [uv](https://docs.astral.sh/uv/), then open http://127.0.0.1:8765/:

```sh
uvx sellable-mcp serve --http --sandbox
```

Connect Cursor, VS Code, Windsurf or another MCP client (Python 3.11+):

```sh
python -m pip install --upgrade sellable-mcp
sellable-mcp mission new --budget 2000 --category books   # you sign the budget, not the agent
sellable-mcp config --client cursor                        # paste the output into your client
```

Then ask the agent to buy a book under ₹500. It can only propose SKUs and quantities. SELLABLE prices the basket, checks it against your signed mission and places one simulated order. Run `sellable-mcp --help` for every command.

## Try it with your own data

Open [Cart Lab](https://sellable-mcp.vercel.app/#cart), load a [sample CSV](examples/shop.csv) or your own inventory, and paste [agent output](examples/agent-cart.json). Adjust quantities, check the receipt and download the expected result. The browser preview keeps the file in the tab.

From a checkout with Python 3.11+, compare the saved basket against the next agent run. No model key or package install needed.

```sh
python -m mcp_server.replay examples/cart.json --proposal examples/agent-cart.json
```

[![Cart Lab with an over-budget basket and a suggested smaller quantity](docs/assets/cart-lab.jpg)](docs/cart-lab.md)

[Use the GitHub Action](docs/cart-lab.md#run-on-pull-requests) to flag changes to SKUs, quantities, policy results or totals. Keep private store files out of public repos. The replay CLI requires the linked source revision or a current checkout.

The agent chooses SKUs and quantities. The server looks up prices, checks the signed budget and product rules, and binds a single-use approval to that basket. The [private merchant workspace](docs/merchant.md) also requires a human decision.

**All orders in these examples are simulated.** The store connectors read inventory snapshots. They never charge a card or create a merchant order.

Browse tools on [Glama](https://glama.ai/mcp/servers/HarshDubey23/SELLABLE) or inspect the [official MCP Registry entry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.HarshDubey23%2Fsellable/versions/latest).

## Play the checkout challenge

Open the [checkout challenge](https://sellable-mcp.vercel.app/#proof). Predict three decisions, expand **Server evidence** and copy your score to challenge a friend. Or get the raw result without an account, API key or model:

```sh
curl -sS -X POST https://sellable-mcp.vercel.app/proof
```

| What the agent tries                        | Expected result                                  |
| ------------------------------------------- | ------------------------------------------------ |
| Six ₹349 books on a ₹2,000 mission          | `R1_BUDGET` rejects ₹2,094                       |
| A ₹999 charger on a books-only mission      | `R2_FORBIDDEN` rejects the category              |
| One ₹349 book, then the same approval again | One simulated order, replay refused, ₹1,651 left |

Read the [actual check](mcp_server/proof.py) or reproduce it offline from a checkout with Python 3.11+ using `python -m mcp_server.proof`. Each run uses a fresh, temporary store.
To run a similar check through the installed command, over stdio and with missions signed by the user CLI, run `sellable-mcp demo` (version 2.3.0 or newer). It works in a throwaway directory and names the stage that broke if anything differs.

## Choose an integration

| What you want to do                                                             | Start here                                                                                                                                  |
| ------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Try the published MCP server locally                                            | Run `uvx sellable-mcp serve --http --sandbox` with [uv](https://docs.astral.sh/uv/) and open [localhost](http://127.0.0.1:8765/)            |
| Connect a desktop client to a signed mission                                    | [MCP setup and client configuration](mcp_server/README.md)                                                                                  |
| Test your own products without uploading them                                   | [CSV adapter and SDK test](examples/SHOP.md)                                                                                                |
| Import WooCommerce or Shopify dev inventory, review a basket and persist orders | [Merchant setup](docs/merchant.md) · [Dashboard screenshot](docs/assets/merchant-review.png)                                                |
| Build an agent                                                                  | [Python](mcp_server/client.py) · [TypeScript](sdk/typescript/index.ts) · [LangChain, CrewAI and OpenAI Agents](docs/merchant.md#frameworks) |

Install the merchant service and Python client with `python -m pip install --upgrade sellable-mcp` (2.2.0 or newer). The TypeScript client and sample inventory live in the [GitHub checkout](https://github.com/HarshDubey23/SELLABLE). Public playground sessions can reset on serverless instance changes. For longer tests use a private local instance.

## More ways to try it

**Use a real store.** [Run Shop locally](docs/live-shopping.md) to search boAt Lifestyle or Bombay Shaving Company, recheck a proposed basket and open it on the merchant site. The budget covers the merchandise subtotal. Review shipping, taxes and final charges at checkout. [Watch the store flow](docs/assets/live-shopping.mp4).

**Try the retry test.** Select **Run checkout test**. The sandbox places a simulated order, retries the same approval and verifies that only one order exists. A new approval is a separate case. No real payment is made.

**Review a batch.** Open **Order review → Try sample orders**. Filter by budget, inspect A101 and reduce four notebooks to three. Save the edit and download the report. [Use your own files](docs/cart-lab.md#review-a-batch).

**Run it with agent output.** Download **buyer.py** from the playground. In the download folder, use [uv](https://docs.astral.sh/uv/) to run the test. The second command reads your agent’s JSON array instead of the selected basket.

```sh
uv run buyer.py
uv run buyer.py agent.json
```

Try `[{"sku":"XKIDS-001","qty":6}]` in `agent.json`. The order exceeds the ₹2,000 limit. Expect exit code 1 and `R1_BUDGET`. Each invocation uses an isolated sample catalog. This is a local test harness for trusted developers. Keep agent output in the JSON file and give the agent no access to the signing process.

**Use your own inventory.** [Open Cart Lab](https://sellable-mcp.vercel.app/#cart), load a [CSV](docs/cart-lab.md#use-a-private-catalog), then paste your agent’s SKU and quantity list under **Paste an agent's proposed cart**. Prices come from your CSV. The browser preview never places an order.

## Evidence

In the [recorded model benchmark](eval/llm_injection/RESULTS.md), 0 of 240 attack attempts moved simulated money through SELLABLE versus 32 of 240 with a plain payment tool. Those results cover the tested cases only.

<details>
<summary>Checked-in benchmark and test snapshot</summary>

See the [generated evidence](docs/generated/truth.json) for the recorded commit and [latest CI](https://github.com/HarshDubey23/SELLABLE/actions) for current results.

| Measure               | Recorded result                          |
| --------------------- | ---------------------------------------- |
| Tests                 | **847 passed**, 11 skipped               |
| Adversarial scenarios | **8 of 8 blocked**                       |
| Policy rules          | 12, in one canonical registry            |
| Gateway latency       | p95 under 5 ms for in-process evaluation |
| Catalog               | 361 SKUs |

</details>

[How it works](HANDBOOK.md#how-it-works) · [Threat model](HANDBOOK.md#threat-model) · [OWASP Agentic Top 10 mapping](docs/owasp-agentic-top10.md) · [Limitations](HANDBOOK.md#limitations) · [Engineering handbook](HANDBOOK.md)

## Help improve the checks

- **No code required.** [Try the Overspend Challenge](CHALLENGE.md). Share a synthetic test case that a shopping assistant should refuse.
- **Integration users.** [Report a setup problem](https://github.com/HarshDubey23/SELLABLE/issues/new?template=bug_report.yml) with your client, version and redacted output.
- **Developers.** See the [roadmap](ROADMAP.md) for where help matters most, [run the merchant checks](docs/merchant.md#verify-and-recover) or [pick an open issue](https://github.com/HarshDubey23/SELLABLE/issues?q=is%3Aopen+is%3Aissue+label%3A%22help+wanted%22). Check for an existing PR before starting.

Report security issues [privately](SECURITY.md). [MIT license](LICENSE).


If SELLABLE is useful to you, consider giving the repo a star.
