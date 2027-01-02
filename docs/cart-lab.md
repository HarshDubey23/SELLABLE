# Turn a shopping agent mistake into a regression test

A model update changes an assistant's order from three notebooks to four. The extra notebook takes the cart over the purchasing limit. Save the intended output once, then compare the next model's output before deploying it.

[Open Cart Lab](https://sellable-mcp.vercel.app/#cart) · [Video walkthrough](https://github.com/HarshDubey23/SELLABLE/raw/refs/heads/main/docs/assets/cart-lab.mp4) · [Sample inventory](../examples/shop.csv) · [Example agent output](../examples/agent-cart.json) · [Example test](../examples/cart.json)

## Review a batch

In **Order review**, click **Try sample orders** to load four cases. Select **Budget**, inspect A101 and reduce the notebooks to three. Save the change to the draft. The total falls from ₹1,190 to ₹915 and the order still needs human review. Undo restores the previous draft.

For your own data, open a catalog, set a limit and category, then import UTF-8 CSV (up to 1 MB and 5,000 lines of orders).

```csv
order_id,sku,qty
A101,PAD-21,4
A101,INK-11,1
A102,PAD-21,2
```

Repeat the order ID for different items. Each order accepts up to 20 distinct catalog SKUs with integer quantities from 1 to 50. The catalog supplies prices. Orders share a stock snapshot. Check combined demand warnings before fulfillment.

**Report CSV** exports every decision with totals in paise. **Draft orders** includes blocked orders too. Resolve invalid rows before exporting the draft. Download edits before refreshing or importing new files. Review runs in this tab and never reserves stock or places an order.

## Run the example without a login

1. The sample cart costs ₹1,190 against a ₹1,000 office budget. Select **Change PAD-21 to 3**. The total drops to ₹915.
2. Select **Paste an agent’s proposed cart**. Try the JSON below. It requests two ink bottles when only one is in stock.
3. Select **Use available stock** and check the new total. Download the test case when the result matches your intended baseline. A rejected basket can also be a valid baseline.

```json
[{"sku":"PAD-21","qty":2},{"sku":"INK-11","qty":2}]
```

The browser previews a fresh mission with one allowed category. It checks budget, category and stock in that order. The agent supplies only SKU and quantity. If an item exceeds stock and removing its excess also fixes an overspend, the receipt suggests that change first. There is no account, payment or live inventory sync. The browser cannot sign a mission or authorize a purchase.

## Use a private catalog

Open a UTF-8 CSV with the columns shown below. They can be in any order, and extra columns are ignored. Use `price_inr` for rupee amounts with at most two decimals, or `price_paise` for integer paise. For the separate [merchant service](merchant.md), use the paise format. Convert store exports to this schema first.

```csv
sku,name,category,price_inr,stock
PAD-21,Grid notebook,office,275.00,10
INK-11,Blue ink,office,90.00,1
USB-32,USB drive,electronics,450.00,3
```

Limits are 1 MB, 5,000 products, 20 distinct lines and 1–50 units per line. Use uppercase SKU identifiers. Set a whole INR budget, choose the allowed category and replace the proposed items. A new CSV starts with one unit of its first product.

The cart editor reads the CSV in the tab. The public MCP sandbox is separate and uses its own catalog. Downloads include the selected SKUs, categories, prices, stock, quantities, policy and expected result. When every item is forbidden, one reference product from the allowed category is included. Keep real fixtures and output private. Use synthetic data in public repositories. CI logs include totals and rule names.

## Replay a folder of saved carts

Keep one trusted Cart Lab export per JSON file. To try two cases, run these
commands from the repository root.

```sh
python -m mcp_server.replay examples/cart-cases
```

The last line should be `{"summary": {"matched": 2, "failed": 0}}`.
The over-budget cart counts as a match because the rejection was expected.
The other cart is exactly at the budget and stops at `PENDING`. Copy the
folder and change one saved total by a paisa to see a failure.

The CLI reads direct children ending in `.json` in filename order. It prints
one JSON line per file, followed by the summary. A malformed case counts as
a failure and the remaining cases still run. Exit 0 means all matched, 1
means at least one failed and 2 means a command error such as an empty folder.
Subfolders are not read recursively. The CLI prints a warning to stderr
listing skipped non-hidden subfolders, including empty ones. Hidden subfolders
such as `.git` are ignored silently. The warning does not change JSON output,
JUnit reports or exit codes.

Use non-sensitive filenames and subfolder names because they appear in the
output. Keep proposal arrays outside this folder. The `--proposal` option
takes a single baseline.

For CI, optionally write a JUnit XML report with:

~~~sh
python -m mcp_server.replay examples/cart-cases --junit report.xml
~~~

The report contains one test case per fixture, using filenames and generic
failure messages rather than cart contents. Mismatches are failures; invalid
fixtures are errors. JSON lines and normal exit codes are unchanged. If
the report cannot be written, the command exits with 2. Use a separate XML
file, never a source fixture.

## Validate fixtures in your editor

A JSON Schema (Draft 2020-12) describing the `sellable/cart-v1` structure lives
at [cart-v1.schema.json](cart-v1.schema.json). Associate it at the editor level
instead of adding a `"$schema"` key inside a fixture file, because
`mcp_server/replay.py` rejects unexpected top-level fields.

Example `.vscode/settings.json` snippet:

```json
{
  "json.schemas": [
    {
      "fileMatch": ["examples/cart.json", "examples/cart-*.json", "examples/cart-cases/*.json"],
      "url": "./docs/cart-v1.schema.json"
    }
  ]
}
```

### Rules that remain enforced in Python

The schema catches missing fields, unexpected keys, invalid enums, boolean
quantities, and out-of-range numbers before replay. `mcp_server/replay.py` still
enforces the rules that cannot be expressed cleanly in Draft 2020-12 alone:

- `catalog` SKU uniqueness after `.strip().upper()` normalization.
- `items` (and `--proposal`) SKUs are trimmed and uppercased (`.strip().upper()`) before `catalog` lookup and duplicate detection.
- `items` SKU uniqueness across rows after normalization.
- `allowed` must match at least one trimmed `category` present in `catalog`.
- `total_paise` must equal the sum of `price_paise * qty` across all items.
- `expected` must match the actual decision returned by the merchant engine.
- Strict integer typing: JSON Schema Draft 2020-12 treats `1.0` as an integer, while Python rejects floats via `type(x) is int`.
- Runtime checks: 128 KiB file size cap, strict JSON parsing, and audit verification (`store.verify_audit()["ok"] and not store.orders()`).

## Check the saved result against the merchant engine

From the repository root with Python 3.11 or later, run the example or replace the paths with your files.

```sh
python -m mcp_server.replay examples/cart.json
python -m mcp_server.replay examples/cart.json --proposal examples/agent-cart.json
```

Without cloning the repo, run the published package with [uv](https://docs.astral.sh/uv/) in the folder containing your downloaded test. The first installation requires network access.

```sh
uvx --from sellable-mcp==2.6.0 sellable-replay cart.json
```

To test the office supply example, select **Change PAD-21 to 3** in the sample store and download the ₹915 baseline as `cart.json`. Save the [original agent output](../examples/agent-cart.json) alongside it as `agent-cart.json`. The following command should exit with code 1 and report `R1_BUDGET` because the fourth notebook takes the total to ₹1,190.

```sh
uvx --from sellable-mcp==2.6.0 sellable-replay cart.json --proposal agent-cart.json
```

For a visual check, expand **Paste an agent's proposed cart**, choose **Open JSON**, then **Check proposal**. Edits to the basket leave the original proposal intact.

The CLI creates a temporary signed mission, evaluates the proposal through the merchant engine, verifies the audit trail and checks that no orders were written. A valid basket stops at `PENDING`. Every invocation starts fresh. It does not test cumulative spend across orders.

Exit 0 means the rule, total and SKU quantities match the saved expectation. Exit 1 means a mismatch or audit failure. Exit 2 means invalid inputs, including unknown SKUs. The optional proposal is a JSON array of SKU and quantity objects, in any order. Use trusted baseline files and keep model output separate. Never let the model supply the baseline.

To see which comparison failed, add `--explain` to a file or folder command. Each result then has a `mismatches` list
with the names of the failed comparisons, always in the order `same_items`, `decision`, `total_paise`, `audit_ok`.
It is empty when the case matched. An invalid file keeps its `error` and has no list.
With `--junit`, the names appear in the JSON lines only and the XML report stays the same.

```sh
python -m mcp_server.replay examples/cart.json --proposal examples/agent-cart.json --explain
```

## Catch a substitution at the same price

The buyer asked for black ink. The agent chose blue. Both cost ₹1,000 and
meet the same office policy. Run these commands from the repository root.

```sh
python -m mcp_server.replay examples/cart-substitution.json
python -m mcp_server.replay examples/cart-substitution.json --proposal examples/agent-substitution.json
```

The first command exits 0. The second intentionally exits 1. Both report
`PENDING` and `total_paise` of 100000, but the second reports `same_items`
and `matched` as false. The cart qualifies for review even though it differs
from the buyer's request. No order is placed.

To test your own agent, replace the proposal file with its SKU and quantity
array. Keep the baseline fixed. Use this exact comparison when the buyer
requires a particular product.

## Run on pull requests

Save the following as `.github/workflows/shopping.yml` in your project. Replace the output path with the file your agent evaluation generates. Without an agent, omit the proposal line to test policy behavior alone. The action runs on a Linux runner with Python installed.

```yaml
name: Shopping regression
on: [pull_request, workflow_dispatch]
permissions:
  contents: read
jobs:
  cart:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          persist-credentials: false
      - uses: actions/setup-python@v6
        with:
          python-version: '3.12'
      - uses: HarshDubey23/SELLABLE@6388ee638f80fbb4ab95c047dac8df4e7ba997da
        with:
          fixture: examples/cart.json
          proposal: examples/agent-cart.json
```

### Use the result in a later step

The pin above predates action outputs. To try them from a checkout of this
revision, replace the replay step with the following two steps. For another
repository, replace `./` with the action pinned to a reviewed commit containing
the outputs.

```yaml
      - uses: ./
        id: cart
        with:
          fixture: examples/cart.json
          proposal: examples/agent-cart.json
      - name: Report the policy result
        if: ${{ !cancelled() && steps.cart.outputs.result_json != '' }}
        env:
          MATCHED: ${{ steps.cart.outputs.matched }}
          DECISION: ${{ steps.cart.outputs.decision }}
          TOTAL: ${{ steps.cart.outputs.total_paise }}
        run: echo "Matched=$MATCHED, decision=$DECISION, total=$TOTAL paise"
```

`matched` is a string (`true` or `false`). An expected rejection is a match.
`result_json` also includes `same_items` and `audit_ok`. A mismatch still
fails the replay step. Invalid input produces no outputs. This example uses
read-only permissions and keeps the total in the workflow log.

For review of actual proposals by an operator, continue to [the merchant workspace](merchant.md). For a public example, share only the steps to reproduce a synthetic case in [the discussion](https://github.com/HarshDubey23/SELLABLE/discussions/71).
