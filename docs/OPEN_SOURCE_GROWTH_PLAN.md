# Open-source growth plan

A maintainer's review of SELLABLE as a community project, written on
15 December 2026 against `main` at `097608d`. It covers where the project
stands, what was changed in this pass, and what to do next. The companion
documents are:

- [CRITICALITY_SCORE_AUDIT.md](CRITICALITY_SCORE_AUDIT.md): the OpenSSF
  criticality score, signal by signal.
- [COMMUNITY_ROADMAP.md](COMMUNITY_ROADMAP.md): milestones and starter tasks.
- [CLAUDE_OSS_ELIGIBILITY.md](CLAUDE_OSS_ELIGIBILITY.md): eligibility for one
  maintainer support program.

The rule for everything below: grow by being useful. No invented users,
contributors, dependents, releases or affiliations.

## 1. Where the project stands

| | 15 December 2026 |
|---|---|
| Licence | MIT |
| Age | First commit 23 Aug 2026; repository created 15 Oct 2026 |
| Stars, forks | 3, 9 |
| Contributors | 10 (9 besides the maintainer, all since November) |
| Issues and PRs | #1 to #73; 70 updated and 47 closed in the last 90 days; 23 open |
| Open PRs | 6 (3 from outside contributors) |
| Releases | v1.0.0, v2.1.0, v2.2.0; on PyPI as `sellable-mcp` since 13 Dec |
| Distribution | PyPI; official MCP Registry entry `io.github.HarshDubey23/sellable` (2.2.0, active) |
| Tests | 746 passing on `main` (`make ci`, about 70 seconds), Linux and Windows in CI |
| Criticality score | About 0.28 (estimate) |

**Strengths a newcomer will notice.** The core idea is narrow and easy to
explain. The gateway is pure and well tested. The README's numbers are
generated from the code, and a test fails the build when a document makes a
claim the evidence does not support. Issue templates, a code of conduct, a
security policy and a contributing guide already exist. Outside contributors
have had PRs merged within days.

**Gaps found in the audit.**

- *Supply chain.* Workflow actions were referenced by tag rather than commit;
  `ci.yml` had no `permissions` block; there was no Dependabot, CodeQL or
  Scorecard workflow, and releases had no provenance. Branch protection could
  not be checked from here.
- *Onboarding.* Setup commands were PowerShell-first, the test command assumed
  `make`, there was no dev container, no maintainer guide, and no stated review
  time.
- *Correctness and polish.* A code review produced 43 findings. 39 are
  written up as public issues (section 3). Four are security-sensitive and are
  being handled privately under [SECURITY.md](../SECURITY.md); they are not
  described here.
- *Housekeeping.* Several open issues look fixed by 2.2.0 but are still open,
  and the oldest open PR has merge conflicts (section 8).

## 2. What changed in this pass

Each change is on its own branch, tested, and waiting for review. Nothing was
merged or released.

| Branch | What it does | Checks |
|---|---|---|
| `ci/supply-chain-hardening` | Pins every action in all 11 workflows to a commit SHA; read-only default token in CI; Dependabot for Actions, pip and npm; CodeQL; OpenSSF Scorecard; build provenance attestations on release, with verification steps in SECURITY.md | `make ci` passes; actionlint clean |
| `docs/contributor-onboarding` | `scripts/ci.py` runs the same gate as `make ci` on any OS; CONTRIBUTING gets "find something to work on", cross-platform setup, a code map and what review looks like; new MAINTAINERS.md; a dev container | full gate passes (751 tests) |
| `examples/anthropic-messages-tools` | A manual tool-use loop on the Anthropic Messages API over SELLABLE's MCP tools, with scripted tests that need no API key | `make ci` passes (750 tests) |
| `docs/growth-reports` | This document and its three companions | `make ci` |

## 3. Issue backlog

39 issues are written and ready to file, each with the problem, evidence from
`main`, why it matters, files, expected behaviour, an approach, acceptance
criteria, tests, a difficulty and labels. 25 are good first issues, 12
intermediate and 2 advanced. They cover MCP protocol handling (9),
performance (2), the clients (3), packaging (5), docs (3), integrations and
observability (5), testing (5), accessibility (2), tooling (1) and the CLI (4).
The [community roadmap](COMMUNITY_ROADMAP.md) lists them by difficulty.

Filing them needs three new labels (`integration`, `performance`, `tooling`);
the script that files them creates those and skips any title that already
exists.

## 4. Ecosystem integrations

| Ecosystem | Status | Next step |
|---|---|---|
| MCP desktop and editor clients (Cursor, VS Code, Windsurf, Zed, Cline, Continue and others) | Documented with `sellable-mcp config` | Protocol `2025-11-25` support (roadmap) |
| Anthropic Messages API | New example on a branch | Merge |
| OpenAI-compatible chat completions | `examples/openai_tools_agent.py` | none |
| OpenAI Agents SDK, CrewAI, LangChain | Adapters in `mcp_server/frameworks.py`; LangChain MCP example | Install extras (issue) |
| LlamaIndex | `examples/llamaindex_agent.py` | none |
| LangGraph with human review | Missing | Issue: LangGraph example with a human-review interrupt |
| Human in the loop | `sellable-merchant` review queue | Accessibility fixes (issue) |
| FastAPI | `apps/api` | Stop doing work at import time (issue) |
| Shopify, WooCommerce, CSV | Read-only inventory import; Shopify live verification pending | An end-to-end development-store example |
| Observability | None | OpenTelemetry spans (issue) |
| Docker | Compose file points at a missing Dockerfile | Two issues |

Priority order: anything that makes SELLABLE work inside a framework people
already use comes first, because adoption by other projects is what produces
dependents and outside mentions. Every example stays runnable without an API
key in CI, like the existing ones.

## 5. Security and supply chain

OpenSSF **Scorecard** grades how a project is built and released; the
**Criticality Score** measures how much the ecosystem relies on it. Only
Scorecard can be improved by maintainers alone. The hardening branch addresses
Pinned-Dependencies, Token-Permissions, Dependency-Update-Tool, SAST and the
provenance half of Signed-Releases.

What only the repository owner can switch on (Settings), recommended in this
order:

1. **Branch protection on `main`:** require pull requests, require the
   "Build & Test" checks to pass, block force pushes and deletion. With one
   maintainer, requiring an approving review would block the maintainer's own
   merges, so leave that off until there is a second maintainer.
2. **Private vulnerability reporting** (Security tab), so reports reach the
   maintainer without a public issue.
3. **Actions: default workflow permissions to read-only**, matching the
   workflows.
4. **Dependabot security updates.**

The agent-specific risks (an agent spending more than it was allowed, or being
talked into it) are what SELLABLE exists to contain, and they are documented
claim by claim in [architecture/security-claims.md](architecture/security-claims.md).

## 6. Distribution

- **PyPI** (`sellable-mcp`): live. Download numbers could not be checked from
  here; check pypistats.org before quoting any.
- **MCP Registry**: live at 2.2.0. Publish each release there too.
- **npm**: the TypeScript client is private (`@sellable/merchant-client`
  0.1.0). Wait until its build is reproducible (issue) before publishing.
- **Lists and directories**: the listing PR on punkpeye/awesome-mcp-servers is
  open. Add SELLABLE to other lists only where it fits the list's own rules.
- **README**: lead with the one-line promise, a 30-second demo command, and
  the install line; keep generated numbers generated.

## 7. Community and outreach

Places where people who would actually use SELLABLE already gather:

| Community | Why it fits | How |
|---|---|---|
| Model Context Protocol discussions | SELLABLE is an MCP server with a novel use | A show-and-tell post after 2.3.0 |
| LangChain / LangGraph forum | Human-review interrupts are a common question | Post the LangGraph example once it exists |
| CrewAI community | Tool adapters exist | Share the adapter with a short demo |
| Agent-payments discussions (AP2, ACP and similar) | Same problem space | Contribute a comparison, not an ad |
| FOSS United and Python India communities | INR-first project, Indian maintainer | Talk or meetup demo |
| Existing contributors | They already know the code | Personal thanks and an invitation |

None of the drafts below has been sent. Each should be sent by the maintainer,
personally, once, and only where the recipient would welcome it.

**To flaviomartil** (three merged PRs, 13 Dec):

> Hi Flavio, thank you for the three fixes you landed in SELLABLE this week,
> especially the issue 63 one. I've just filed a set of scoped issues on the MCP
> transport, and "JSON-RPC envelope is not validated" looks close to what you
> fixed. Would you like first pick? No pressure at all.

**To HarshitSaini111** (four merged PRs and an open one on exact paise parsing):

> Hi Harshit, thanks for the steady run of PRs. I'm reviewing #73 this week.
> Since you know the money paths well, the property test "an APPROVE never
> exceeds budget or scope" might interest you. It's yours if you want it.

**To Chandan-yad** (two merged PRs and an open one on reserving budget):

> Hi Chandan, thanks for #30 and #31. I'll review #46 this week; the idea is
> right and I want to check how it interacts with expiry. If you'd like
> something smaller meanwhile, "mission revoke is not idempotent" is a good fit.

**Model Context Protocol show-and-tell** (after 2.3.0):

> SELLABLE is an MIT-licensed MCP server that lets an agent shop without ever
> seeing an amount or a payee. The agent proposes a basket by SKU; a
> deterministic gateway checks it against a mission the user signed and issues
> a single-use approval for exactly that basket. It's on PyPI and in the MCP
> Registry. I'd value feedback on how we expose approvals as tools, and there
> are good first issues on the protocol handling if anyone wants to help.

## 8. Housekeeping for the maintainer

- Close #38, #39 and #40: checked on `main`, the validation, stock recheck and
  `uvx` config they ask for shipped in 2.2.0.
- Close #7 (plurals, fixed by #70) and #20 (`config` output) after a quick
  check; check whether #11 is still current.
- PR #26 has merge conflicts with `main`; merge `main` into it rather than
  rebasing.
- Review the three outside PRs (#46, #55, #73). Fast first responses are the
  single best predictor of a contributor coming back.
- Regenerate `docs/generated/truth.json` after these branches merge so the
  README's test count is current.

## 9. What to measure

Check monthly, from GitHub and PyPI, and write the numbers down with the date:
contributors with a merged PR (and how many are new), median time to first
response on issues and PRs, issues closed, releases, outside repositories that
reference SELLABLE, PyPI downloads, and the criticality score (official CLI).
Judge the plan by the first two; the rest follow them.
