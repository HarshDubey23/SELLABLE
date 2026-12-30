# SELLABLE and agent commerce protocols

SELLABLE is a deterministic check that runs before checkout. An agent
proposes SKUs and quantities; SELLABLE prices the basket from its own
catalog, checks it against the mission the user signed, and binds a
single-use approval to that exact basket. It does not replace a commerce
or payment protocol. It sits in front of one.

This page says what SELLABLE implements today for each protocol, so nobody
mistakes an adapter for conformance.

## Status

| Protocol | Maintained by | What SELLABLE has today | What it does not have yet |
| :--- | :--- | :--- | :--- |
| **ACP** (Agentic Commerce Protocol) | OpenAI and Stripe | An adapter at `/protocol/acp/checkout_sessions` that targets version `2026-04-17`: create, update, complete and cancel, with every response checked against that version's JSON Schema in tests ([details](#acp-checkout-sessions)) | Requests that match the published schemas, `GET` on a session, `Idempotency-Key` replay, delegated payment tokens, order webhooks |
| **AP2** (Agent Payments Protocol) | Created by Google, contributed to the FIDO Alliance in 2026 | An AP2-inspired adapter at `/protocol/ap2/mandates/evaluate` that verifies SELLABLE's own signed intent and cart mandates and binds their ceiling, scope and expiry through rule R12 | The official AP2 types and JSON schemas, the current checkout and payment mandate names, interoperability tests against the AP2 samples |
| **UCP** (Universal Commerce Protocol) | Google with retail partners | [`sellable-mcp check`](../store-check.md) shops a live store over UCP's MCP transport: profile, catalog search and cart | A checkout adapter, conformance checks and the REST transport |
| **x402** | Coinbase, now the x402 Foundation | A deliberate `501` stub. SELLABLE refuses rather than simulate an irreversible crypto rail | Everything; out of scope until there is a safe test rail |
| **NPCI UAP** (UPI agent payments) | NPCI | Signed missions, rupee budgets and paise-exact arithmetic that a UPI agent flow would need | Any UAP message format; SELLABLE has nothing to test against yet |

## ACP checkout sessions

A session is stored in SQLite with its status, the signed mission, the
latest approval and the latest quote.

| Call | What it does |
| :--- | :--- |
| `POST /checkout_sessions` | Prices the basket and runs the gateway. Approved is `ready_for_payment`, rejected is `not_ready_for_payment` |
| `POST /checkout_sessions/{id}` | Replaces the basket, runs the gateway again and stores the new approval and quote. The old pair can no longer be completed |
| `POST /checkout_sessions/{id}/complete` | Claims the session, then places the order through `tool_create_order`. Works once |
| `POST /checkout_sessions/{id}/cancel` | Closes the session. The unused approval is left to expire |

If the payment result is unknown, the session stays `complete_in_progress`,
the reply is a `202`, and a second complete is refused. A quote lasts 30
minutes; after that complete is refused until the client updates.

`completed` means the order was created. The buyer pays on the checkout page
in `order.permalink_url`.

Requests carry three things ACP does not define: the signed `mission` on
create, a `quantity` on each line item, and the user's `intent_mandate` and
`cart_mandate` on complete. The gateway's answer is in `metadata.executor`.

## What every adapter guarantees

The adapters translate and never decide. Three invariants are checked by
`tests/invariants/test_protocol_adapter_invariants.py`:

- an adapter must not import `apps.api.gateway`;
- an adapter must not construct a verdict;
- an adapter must not contain rule logic.

All money decisions stay in the gateway, whichever protocol the request
arrived through. Rule R12 re-checks the protocol's own limits (merchant,
category, amount ceiling, validity window) at decision time and rejects
with the field path that drifted.

## Where help is most useful

1. Replace the AP2-inspired mandates with the official AP2 types, keeping
   R12 as the enforcement point.
2. Add a UCP checkout adapter with the same three invariants.
3. Add ACP and UCP conformance checks to the Cart replay GitHub Action, so
   a team can test its own agent's protocol traffic in CI.

Open an issue before starting any of these; each touches the money path
and needs a refusal-path test.
