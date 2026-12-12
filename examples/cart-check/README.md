# Will the new price list break a shopping rule?

A team buys a book and a pen for each trainee. A purchasing agent may propose
up to ₹365 per kit. Use a catalog export and examples of the carts you expect
to pass or fail to check a supplier's proposed price list before you accept it.

## Run the example

Install Python 3.10+ and use a checkout of this revision. No third-party packages,
account, network connection, or payment keys are needed for the check.

**Windows** — Double-click [Review.cmd](Review.cmd) in the checkout. It reads the
three example files, writes a report in your temporary folder and opens it in
your browser. The file remains there until removed. Avoid sensitive case names.

**Any platform** — Run these commands from the repository root. Substitute
`python3` if needed. First establish that the existing catalog matches the rules.

```sh
python -m mcp_server.server check examples/cart-check/current.csv examples/cart-check/cases.json
```

Now substitute the proposed prices and save an HTML report.

```sh
python -m mcp_server.server check examples/cart-check/current.csv examples/cart-check/cases.json --compare examples/cart-check/next.csv --html proposed.html
```

Open `proposed.html`. The training kit changes from ₹364 to ₹384 and triggers
`R1_BUDGET`. The other decisions still match. Two copies cost more as well, but
that basket was already refused. A price change and a decision change are different.

## Use your own export

1. Copy [current.csv](current.csv). Use UTF-8 CSV, preserve SKU leading zeros and
   include exactly the three columns shown. Give each SKU a unique row. Prices are
   positive integer **paise**. For ₹349.50 enter `34950`. There is no currency conversion.
2. Copy [cases.json](cases.json). Start with one real basket, removing names,
   addresses and order identifiers. Keep policy and expected outcomes under human
   review. Import only SKU and quantity from the agent's proposed items.
3. Add an exact-limit case and a refusal. Keep category names and SKUs case-sensitive.
   For a price comparison, keep all referenced SKUs in both catalogs.
4. Run the first command against your files. Review any mismatches before comparing
   a new export. Do not change the expected results just to make the check pass.

```csv
sku,category,price_paise
BOOK,books,34900
PEN,stationery,1500
```

```json
[
  {
    "name": "Training kit",
    "limit_paise": 36500,
    "allow": ["books", "stationery"],
    "forbid": ["electronics"],
    "items": [{"sku": "BOOK", "qty": 1}, {"sku": "PEN", "qty": 1}],
    "expect": "APPROVE"
  }
]
```

`forbid` is optional. Expect the **first** applicable result in gateway order.
`R1_BUDGET` means the basket exceeds the limit. `R2_FORBIDDEN` means an explicitly
excluded category. `R5_SCOPE` means a category outside the allow list. `APPROVE`
means the basket passed. A correct refusal counts as a passing test.

## Use in automation

After installing the checkout with `python -m pip install .`, you can run the installed
command from a directory containing your own files.

```sh
sellable-mcp check current.csv cases.json --json
sellable-mcp check current.csv cases.json --compare next.csv --json
```

| Exit | Meaning |
| --- | --- |
| 0 | All evaluated decisions match expectations. |
| 1 | At least one decision differs from its expectation. The report is still valid. |
| 2 | Invalid input or output path. Check stderr. Existing HTML files are never overwritten. |

With `--compare`, exit status reflects the **candidate** against expectations.
`changed` counts decision differences from the baseline, even if the candidate fixed
a previous mismatch. Use both commands to require both catalogs to match.
The JSON contains `cases`, `failed` and `changed`. Each row includes the observed
reason, total in paise and optional baseline. Treat reports as private business data.

## Scope

Each case uses a newly constructed test mission signed with an ephemeral in-memory
key and the [existing policy engine](../../apps/api/gateway/engine.py).
The simulator assumes fixed catalog prices, one allowed merchant, a valid time window,
and fresh state. It does not test stock, real approvals, past purchases, negotiation,
tax, shipping, intent inference, provider behavior or the authenticity of an export.
It does not import products into MCP, sign a live mission or test an agent's reasoning.

## Contribute a useful case

Include the smallest anonymized CSV and JSON that reproduce your result. Explain
the business rule in plain language and specify the expected first decision.
Run `python -m pytest -q tests/mcp/test_cart_check.py` before submitting.

Design references include [agentreplay](https://github.com/NAMAN-VERMA-02/agentreplay)
for repeatable comparisons, [capproof](https://github.com/NAMAN-VERMA-02/capproof)
for checking outcomes against expectations outside the system under test, and
[TokenTax](https://github.com/NAMAN-VERMA-02/tokentax) for holding inputs constant.
The [Visa Agentic Commerce Benchmark](https://arxiv.org/abs/2612.03215) and
[EComAgentBench](https://arxiv.org/abs/2606.17698) cover broader shopping-agent evaluation.
This tool checks only explicit basket constraints. The [AP2 flows](https://ap2-protocol.org/ap2/flows/)
informed the distinction between a proposed cart and authorization. This check does
not implement or certify that protocol.
