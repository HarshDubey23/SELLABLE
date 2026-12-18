# langchain-sellable

LangChain toolkit for [SELLABLE](https://github.com/HarshDubey23/SELLABLE), an open-source MCP server for testing AI shopping agents before they touch real money.

The agent can search the catalog and propose a basket by SKU and quantity. It never supplies a price, payee or budget. SELLABLE prices the basket, checks it against a mission a human signed (budget, allowed and forbidden categories, expiry) and holds it for a separate human approval. Only then can the agent place the order, once. All orders are simulated.

## Install

```sh
pip install langchain-sellable
```

## Start a private merchant endpoint

```sh
export SELLABLE_AGENT_TOKEN=$(python -c "import secrets; print(secrets.token_hex(32))")
export SELLABLE_REVIEW_TOKEN=$(python -c "import secrets; print(secrets.token_hex(32))")
python -m mcp_server.merchant csv shop.csv --budget 1000 --allow office --forbid electronics
```

This serves `http://127.0.0.1:8795/mcp` for the agent and a review page for the human at `http://127.0.0.1:8795/`. See the [merchant guide](https://github.com/HarshDubey23/SELLABLE/blob/main/docs/merchant.md) for WooCommerce and Shopify dev stores.

## Use the toolkit

```python
from langchain.agents import create_agent
from langchain_sellable import SellableToolkit

tools = SellableToolkit.from_token().get_tools()  # reads SELLABLE_AGENT_TOKEN
agent = create_agent("openai:gpt-4o-mini", tools)
agent.invoke({"messages": [{"role": "user", "content": "Buy one grid notebook"}]})
```

| Tool | What it does |
|---|---|
| `missions` | List signed missions with remaining budget and category limits |
| `search` | Find SKUs, stock and prices |
| `propose` | Check a basket; returns `PENDING` with an `approval_id`, or the rule that refused it |
| `place` | Place the simulated order after a human approved it; refused before approval and on reuse |
| `orders` | Read placed orders |

The endpoint must be `http://127.0.0.1:<port>/mcp`. The client refuses anything else.

## Tests

From a SELLABLE checkout:

```sh
pip install -e integrations/langchain-sellable pytest
pytest integrations/langchain-sellable/tests
```

## License

MIT
