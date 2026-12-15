# Community roadmap

Where SELLABLE is going next, and where a new contributor can help. Written on
15 December 2026. Issue titles below match the issues as they will be filed;
look them up on the [issue list](https://github.com/HarshDubey23/SELLABLE/issues)
under the same names.

New here? Read [CONTRIBUTING.md](../CONTRIBUTING.md), pick an issue labelled
`good first issue`, and comment to claim it. Review usually starts within
about three days.

## Direction

SELLABLE should become the reference for one narrow promise: an AI agent can
shop, but it can only spend what a person signed for, and every decision can be
checked afterwards. Everything on this page serves one of three goals:

1. **Correct under pressure.** The gateway, the MCP transport and the audit log
   behave predictably on bad input and under load.
2. **Easy to adopt.** It drops into the agent framework someone already uses,
   installs cleanly, and is documented for every platform.
3. **Easy to join.** Small, well-described tasks, fast review, and credit for
   every contribution.

## Milestones

### Next 7 days

- Publish the prepared issue backlog and pin a "start here" issue.
- Merge the supply-chain hardening (pinned actions, Dependabot, CodeQL,
  Scorecard, build provenance) and the contributor onboarding branch.
- Merge the Anthropic Messages API example.
- Close issues already fixed by 2.2.0, and resolve the conflicts on the open
  demo PR.
- Turn on branch protection for `main` and private vulnerability reporting.

### Next 30 days

- MCP correctness: every malformed request gets a JSON-RPC error, never a crash
  or silence.
- Clients: the Python and TypeScript clients surface the server's error message
  and support multi-item baskets.
- Packaging: the wheel contains only what it needs, ships `py.typed`, and the
  version lives in one place.
- Docs: Linux and macOS commands next to every PowerShell one.
- Release 2.3.0 when these land, with every contributor named in the changelog.

### Next 90 days

- Protocol: negotiate MCP `2025-11-25`, check the protocol-version header, and
  declare `outputSchema` for structured results.
- Integrations: a LangGraph example with a human-review interrupt, optional
  OpenTelemetry spans, and a working Docker setup.
- Testing: property-based tests for the budget, scope and audit invariants.
- Performance: append to the audit chain without re-reading it.
- Plan a 3.0 release with a stable, documented client API.

## Where to start

Difficulty is a guess at how much of the codebase you need to understand, not
how much code you write.

### Good first issues

Each of these touches one or two files and has a test described in the issue.

| Area | Issue |
|---|---|
| MCP transport | Malformed params or tool name crashes the stdio server |
| MCP transport | Sandbox initialize with ?budget=inf returns no response |
| MCP transport | JSON-RPC envelope is not validated; responses get "method not found" |
| MCP transport | Add title and complete tool annotations |
| MCP transport | HTTP server answers with HTTP/1.0, so every request opens a new connection |
| Performance | search_catalog re-reads orders.json once per result |
| Clients | Python and TypeScript clients discard the server's error message |
| Clients | Clients cannot send multi-item baskets and miss several tools |
| Clients | TypeScript SDK build is not reproducible and Node version is inconsistent |
| Packaging | python -m mcp_server does nothing useful |
| Packaging | Framework adapters have no install extras |
| Packaging | Version string duplicated in six places; docs pin an old release |
| Docs | PyPI README links to screenshots with repository-relative paths |
| Docs | Merchant setup gives PowerShell commands only |
| Docker | docker-compose.yml points to a Dockerfile that does not exist |
| Docker | Dockerfiles run as root, have no HEALTHCHECK and no .dockerignore |
| Testing | The test suite writes into the working tree |
| Testing | Property test: sources.add price parsing |
| Accessibility | Merchant review page: unlabelled decision buttons, lost focus, weak field border |
| Accessibility | Landing page: identical "Copy" buttons, incomplete tab pattern, table without headers |
| Tooling | Lint only covers three directories; no pre-commit |
| CLI | mission new signs a mission whose category is both allowed and forbidden |
| CLI | mission revoke is not idempotent and reports errors on stdout |
| CLI | CLI lacks filters the tools already support |
| CLI | sellable-replay hides why it failed |

### Intermediate

These need some understanding of how the MCP server, the gateway or the
packaging fit together.

| Area | Issue |
|---|---|
| MCP protocol | MCP-Protocol-Version header is never checked |
| MCP protocol | Wrong argument types give inconsistent errors that leak Python internals |
| MCP protocol | Declare outputSchema for tools that return structuredContent |
| MCP protocol | Negotiate protocol version 2025-11-25 |
| Packaging | The wheel ships 26 unimportable FastAPI modules under a top-level apps package |
| Packaging | No py.typed; the public client is untyped |
| Integrations | LangGraph example with a human-review interrupt |
| API | Importing apps.api.main does boot work and prints 14 lines |
| Observability | Optional structured logs and OpenTelemetry spans per tool call |
| Testing | Chaos drills call live Razorpay even with dummy keys |
| Testing | Property test: an APPROVE never exceeds budget or scope |
| Testing | Property test: audit log round trip and damage position |

### Advanced

These change core behaviour. Please discuss the approach in the issue before
writing code.

| Area | Issue |
|---|---|
| Performance | Every audit append re-reads and re-hashes the whole chain |
| Architecture | MCP server selects its store by mutating os.environ, so it cannot be embedded |

## Ideas not yet filed

Open a discussion first if you want to take one of these on.

- A WooCommerce or Shopify example that runs end to end against a development
  store.
- A `sellable-mcp doctor --json` mode for CI checks in downstream projects.
- Translations of the quickstart.

## Rules that do not change

Whatever is built, these invariants from [AGENTS.md](../AGENTS.md) hold: the
model never supplies an amount or a payee, approvals are single-use and bound
to one basket, and the audit log stays verifiable. A change that weakens one of
them will not be merged, however useful it is otherwise.

Security problems are not filed as issues. Follow [SECURITY.md](../SECURITY.md).
