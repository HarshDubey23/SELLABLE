# Walkthroughs

**Use a real store.** [Run Shop locally](live-shopping.md) to search boAt Lifestyle or Bombay Shaving Company, recheck a proposed basket and open it on the merchant site. The budget covers the merchandise subtotal. Review shipping, taxes and final charges at checkout. [Watch the store flow](assets/live-shopping.mp4).

**Try the retry test.** Select **Run checkout test**. The sandbox places a simulated order, retries the same approval and verifies that only one order exists. A new approval is a separate case. No real payment is made.

**Review a batch.** Open **Order review → Try sample orders**. Filter by budget, inspect A101 and reduce four notebooks to three. Save the edit and download the report. [Use your own files](cart-lab.md#review-a-batch).

**Run it with agent output.** Download **buyer.py** from the playground. In the download folder, use [uv](https://docs.astral.sh/uv/) to run the test. The second command reads your agent’s JSON array instead of the selected basket.

```sh
uv run buyer.py
uv run buyer.py agent.json
```

Try `[{"sku":"XKIDS-001","qty":6}]` in `agent.json`. The order exceeds the ₹2,000 limit. Expect exit code 1 and `R1_BUDGET`. Each invocation uses an isolated sample catalog. This is a local test harness for trusted developers. Keep agent output in the JSON file and give the agent no access to the signing process.

**Use your own inventory.** [Open Cart Lab](https://sellable-mcp.vercel.app/#cart), load a [CSV](cart-lab.md#use-a-private-catalog), then paste your agent’s SKU and quantity list under **Paste an agent's proposed cart**. Prices come from your CSV. The browser preview never places an order.
