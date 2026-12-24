# Roadmap

SELLABLE's job is to let teams test a shopping agent before it touches
money. Work is grouped by what it does for someone using SELLABLE. Each
area lists issues that are open now; comment on one before you start, and
check for an existing pull request first.

Last updated: December 2026.

## 1. Make the live store check cover more stores

`sellable-mcp check` ([guide](docs/store-check.md)) tells a store owner where
an AI agent gets stuck. Results from real stores decide what comes next.

- Support UCP's REST transport, which WooCommerce uses
- Check several buyer countries in one run
- Compare the agent's price with the price on the product page
- Follow the cart link and confirm a person can finish the purchase

## 2. Speak the agent commerce protocols

Teams are building on ACP, UCP and AP2. SELLABLE is most useful when it
checks the traffic those agents actually send. Today it has an ACP-style
and an AP2-inspired adapter, and for UCP a live store check; see
[PROTOCOL_POSITION.md](docs/engineering/PROTOCOL_POSITION.md).

- Complete the ACP checkout session lifecycle (#142)
- Use the official AP2 mandate types and schemas in place of SELLABLE's own
- Add a UCP checkout adapter with the same adapter invariants
- Add protocol checks to the Cart replay GitHub Action

These touch the money path. They need a refusal-path test and a short note
on why the change is safe; [AGENTS.md](AGENTS.md) lists the invariants.

## 3. Meet agents where they are built

A working example in a framework is often the first thing a new user runs.
Each example should shop inside a signed mission and stop for a human where
the mission says so.

- LangGraph with a human-review interrupt (#116)
- CrewAI (#167)
- Pydantic AI (#136)
- Google ADK through McpToolset (#137)
- TypeScript with the AI SDK MCP client (#138)

## 4. Make the CI check easy to adopt

- Give the Cart replay Action outputs a workflow can act on (#148)
- One command that checks a local install: `sellable-mcp doctor` (#150)
- Serve your own CSV catalog from the package (#170)

## 5. Widen what the checks cover

- Attack scenario A10: currency swapped after approval (#206)
- A Stripe test-mode provider behind `MoneyProvider` (#141)
- Currencies other than rupees, with samples in USD and EUR

## Not planned

- An x402 rail. The adapter refuses on purpose until there is a safe test
  rail to check against.
