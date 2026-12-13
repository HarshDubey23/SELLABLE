# Connect your inventory to an MCP client

Use this local adapter for **pre-checkout testing**. A purchasing assistant can search your own catalog, submit baskets for a signed budget and simulate orders. Use a dedicated test machine or user account. Only give the agent MCP tools. An agent with shell or file access to the signing key or CSV can bypass those boundaries.

## 1. Prepare a snapshot

Clone SELLABLE and install [uv](https://docs.astral.sh/uv/). Start with [shop.csv](shop.csv), then export a UTF-8 CSV using the exact same column names and order. Include only product data you are comfortable exposing to your chosen MCP client and its model.

```csv
sku,name,category,price_paise,stock
PAD-21,Grid notebook,office,27500,10
INK-11,Blue ink,office,9000,1
USB-32,USB drive,electronics,45000,3
```

Prices are positive integer paise in INR. 27500 means ₹275. Stock is a nonnegative integer. Each unique SKU uses letters, digits, dots, underscores or hyphens and starts with a letter or digit. The adapter uppercases SKUs and fixes both price bounds to the snapshot price.

## 2. Sign a mission as the operator

From the repository root, run this command under the same user account as the MCP server. Substitute your path and category names. Omit the forbidden category option if it is absent from the CSV.

```sh
uv run --isolated --no-project --with sellable-mcp==2.1.0 python examples/shop_mcp.py examples/shop.csv mission new --budget 1000 --category office --forbid electronics
```

Each unique file path and content hash gets separate state under `~/.sellable/snapshots` or `SELLABLE_HOME/snapshots`. After changing the CSV, restart the server and sign a new mission. Reverting to an earlier file at the same path reopens its old state. Use one process per snapshot. This file-backed demo does not coordinate concurrent writers or reserve stock across outstanding approvals.

## 3. Connect over stdio

Replace both absolute paths below. On Windows, forward slashes work in JSON paths such as `C:/projects/SELLABLE/examples/shop.csv`. Set the same home directory for both commands if you override it.

```json
{
  "mcpServers": {
    "sellable-shop": {
      "command": "uv",
      "args": ["run", "--isolated", "--no-project", "--with", "sellable-mcp==2.1.0", "python", "/absolute/path/to/SELLABLE/examples/shop_mcp.py", "/absolute/path/to/SELLABLE/examples/shop.csv"]
    }
  }
}
```

Ask your client to list active missions, propose two grid notebooks, then show you the decision before placing a simulated order. Inspect `list_orders` and `verify_audit_log`. At ₹275 per notebook, a fresh ₹1,000 budget should have ₹450 left after that order.

## 4. Reproduce the checks

These commands use the [official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). The first uses an isolated temporary home with the sample CSV. The second uses the public sample catalog over Streamable HTTP. Neither uses your private mission.

```sh
uv run --isolated --no-project --with "mcp>=1.23,<2" --with sellable-mcp==2.1.0 python examples/check_shop.py
uv run --isolated --no-project --with "mcp>=1.23,<2" python examples/check_shop.py --remote
```

The checks cover budget and category refusals, one approved order, replay refusal, read-back, the remaining balance and audit integrity. The CSV test also checks insufficient stock. A serverless session may expire during the remote test. Start a fresh test if this happens. For durable multi-user checkout, inventory reservations, transactional order persistence and a merchant integration are still required.
