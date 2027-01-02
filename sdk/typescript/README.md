# `@sellable/merchant-client`

Sessionless TypeScript client for the SELLABLE private loopback merchant MCP endpoint (`http://127.0.0.1:<port>/mcp`). Requires **Node.js 22+**.

> **Status:** `@sellable/merchant-client` is the working package name pending npm scope verification. This package is currently marked `"private": true` and is not published to npm yet.

## Build and verify locally

```sh
cd sdk/typescript
npm ci --ignore-scripts
npm run build
npm test
npm run pack:check
```

`npm run pack:check` creates a tarball with `npm pack`, verifies the archive contains only the expected files (`package.json`, `README.md`, `dist/index.js`, and `dist/index.d.ts`), installs it into a clean temporary ESM consumer project, checks runtime ESM import, and runs `tsc --noEmit` against the shipped type declarations.

## Usage

Keep agent tokens on the server; do not expose them in browser code.

```ts
import {
  Sellable,
  type Approval,
  type BasketItem,
  type Mission,
  type Order,
  type Policy,
  type Product,
  type Proposal,
  type SearchOptions,
} from "@sellable/merchant-client";

const client = await Sellable.connect(process.env.SELLABLE_AGENT_TOKEN!);

const missions: Mission[] = await client.missions();
const options: SearchOptions = { category: "books", maxPriceInr: 1000, maxResults: 5 };
const products: Product[] = await client.search("python", undefined, options);
const categories = await client.listCategories();
const policy: Policy = await client.getPolicy();

const basket: BasketItem[] = [{ sku: products[0].sku, qty: 1 }];
const proposal: Proposal = await client.propose(missions[0].mission_id, basket);

if (proposal.decision === "PENDING") {
  const result = await client.place(proposal.approval_id);
  if (result.status === "PAID") {
    const order: Order = await client.getOrder(result.order_id);
    console.log(order.order_id);
  }
}

console.log(categories, policy.rules.length, await client.audit());
```

If the reply to `propose` was lost, don't propose the basket again. Its approval may still hold budget, and `approvals` finds it:

```ts
const open: Approval[] = await client.approvals(missions[0].mission_id);
for (const a of open) console.log(a.approval_id, a.decision, a.items, a.amount, a.expires_in_seconds);
```

It lists the mission's approvals that are not used or expired yet. Pass the matching `approval_id` to `place`.

`Sellable.connect(token, url?)` accepts only non-empty tokens and private loopback `http://127.0.0.1[:port]/mcp` URLs with no credentials, query string, or hash fragment.

## License

MIT — see the repository root `LICENSE`.
