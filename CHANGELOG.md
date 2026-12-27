# Changelog

All notable changes to SELLABLE are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). The version number is the one the
MCP server reports to clients (`mcp_server/server.py`) and the one published
on PyPI as `sellable-mcp`.

## [Unreleased]

### Added
- `examples/anthropic_tools_agent.py`: SELLABLE's MCP tools in a manual tool-use loop on the
  Anthropic Messages API, with scripted tests that need no API key. The SDK is optional.
- `sellable-mcp catalog search --cursor` prints the next page of results. An invalid cursor exits with code 1 (#275, by [haseeb786-code](https://github.com/haseeb786-code)).

### Fixed
- Chaos drills use Razorpay test mode only when real test keys are set (`razorpay_credentials_present()`), so the test suite's placeholder keys no longer send requests to api.razorpay.com. The chaos tests now fail if a drill looks up or connects to any host off this machine.
- The MCP server answers with an error when a request's `params` is not an object or its tool name is not text. Such a request used to end the session (#96, by [SaltGardenia](https://github.com/SaltGardenia)).
- The MCP server answers with a parse error when a message is not UTF-8 or is nested too deeply. It used to stop over stdio (#276) and drop the connection over HTTP (#277, both by [SaltGardenia](https://github.com/SaltGardenia)).
- The HTTP server answers a request with a very long number, or with a list as the `params` of a tool call, instead of dropping the connection. A very long number no longer stops the stdio server either (#312).
- The sandbox uses the default budget or time limit when the one in the mission URL is infinite. It used to drop the connection (#97, by [SaltGardenia](https://github.com/SaltGardenia)).
- `sellable-mcp serve --http` gives a clear error for a port it cannot use, also when the port comes from `PORT`. It used to print a traceback (#270, by [SaltGardenia](https://github.com/SaltGardenia)).
- The setup page shows an `http://` address when you open it through localhost or an IP address (#279, by [SaltGardenia](https://github.com/SaltGardenia)).
- The gateway's `evaluate()` rejects a proposal with no items (`INPUT_MISSING`) instead of approving it, so callers other than the MCP tool cannot mint an approval for an empty basket, and `propose_purchase` writes its `INVALID_BASKET` rejections to the audit log like its other early rejections (#38).
- A damaged missions file ends a CLI command with exit code 2 and one line that names the file, instead of a traceback (#272, by [SaltGardenia](https://github.com/SaltGardenia)).
- The merchant setup explains in one line why the Shopify CLI failed or timed out, and leaves out tokens (#286, by [SaltGardenia](https://github.com/SaltGardenia)).
- `sellable-mcp catalog search` exits with code 1 when the category does not exist (#274, by [haseeb786-code](https://github.com/haseeb786-code)).
- A catalog search for text without any English letters or digits, such as Hindi, finds nothing. It used to return the whole catalog (#267, by [Thisismeyassine](https://github.com/Thisismeyassine)).
- Catalog search ignores filler words such as "for" and "the" next to other words (#268, by [Thisismeyassine](https://github.com/Thisismeyassine)).
- Two pairs of demo products no longer share a name (#287, by [SaltGardenia](https://github.com/SaltGardenia)).

## [2.5.1] - 2026-12-26

### Added
- `sellable-mcp check --markdown` prints the result as a Markdown table, and the example workflow shows it on the GitHub Actions run's summary page (#256, by [ysfce](https://github.com/ysfce)).
- Filter catalog searches by maximum price and list the orders of a single mission from the CLI (#131, by [Anshieee](https://github.com/Anshieee)).
- `python -m mcp_server` starts the server and runs every CLI command, for when `sellable-mcp` is not on PATH (#110, by [Nandanaaaah](https://github.com/Nandanaaaah)).

### Fixed
- The store check shows prices in 14 more currencies with the right number of decimals, including the CFA francs, the Ugandan shilling and the Iraqi dinar (#280, by [jay23606](https://github.com/jay23606)).
- The store check keeps its report when a store's cart crashes on a sold-out item. That is now reported as a problem with the store (#281, by [jay23606](https://github.com/jay23606)).
- The store check says "1 product" and "1 variant" instead of "1 products" and "1 variants" (#283, by [haseeb786-code](https://github.com/haseeb786-code)).
- `mission new` no longer repeats a category in the signed mission when `--category` or `--forbid` names it twice (#273, by [haseeb786-code](https://github.com/haseeb786-code) and [saftman](https://github.com/saftman)).
- A `SELLABLE_HOME` that starts with `~` points to your home folder. It used to create a folder named `~` (#271, by [haseeb786-code](https://github.com/haseeb786-code)).

### Security
- `sellable-mcp serve --http` without a token accepted requests from any website. If your browser let a page reach local servers, that page could read your missions and place simulated orders in them. The server now answers only programs and pages on your own computer. If you connect a web page from another address, list it in `SELLABLE_ALLOWED_ORIGINS`. Servers with a token, the sandbox and desktop clients are not affected.

## [2.5.0] - 2026-12-25

### Added
- The sandbox website opens on a store check: enter a store address and see what an AI agent would hit before checkout, without installing anything. It only contacts public hosts, walks a store at most once a minute and allows each client 10 checks a minute.
- The store check covers stores that offer UCP over REST, which is what WooCommerce 11.4 does (#252).
- An address the store publishes for agents that is missing or crashes is reported as a problem with the store. It used to end as "could not check".
- `sellable-mcp check` waits up to 10 seconds and tries once more when a store answers HTTP 429 with a `Retry-After` header (#257, by [RealAkhlys](https://github.com/RealAkhlys)).

### Fixed
- Two MCP clients that share one `SELLABLE_HOME` could spend a single-use approval twice. Tool calls and CLI commands now take turns (#261). See the [security evaluation](docs/security-evaluation.md).
- The Vercel deployment counts each visitor separately for rate limits. All visitors shared one allowance before.
- The store check no longer reports every item on a Salla store as refused, and no longer reports tax or an automatic discount listed on its own cart line as a price mismatch.
- The store check sends the `UCP-Agent` header and a browse filter, which strict UCP stores require, and repeats the store's own explanation when it refuses.

## [2.4.0] - 2026-12-24

### Added
- `sellable-mcp check <store>` shops a live store the way an AI agent does and stops before checkout. It reports items the cart refuses although search lists them in stock, and prices or currencies that differ between search and cart. See [the guide](docs/store-check.md).
- Command summaries and argument descriptions in `sellable-mcp --help` and every subcommand help page (#155).
- `langchain-sellable`, a LangChain toolkit package in `integrations/langchain-sellable`. It reuses the existing merchant client and framework adapter, and its tests check that no tool takes an amount, price or payee and that an order needs a human approval.
- [OWASP Agentic Top 10 mapping](docs/owasp-agentic-top10.md) for the eight adversarial scenarios, with a test that fails when a scenario is missing from it.
- An asynchronous Python merchant client with concurrent requests and no additional dependencies (#176).
- Page through `search_catalog` results by passing `next_cursor` back as `cursor`. Python's `search_page` and TypeScript's `searchPage` expose the cursor (#168).
- A LangGraph example that pauses for human review on `PENDING` (#230).
- Optional `langchain`, `crewai`, `openai-agents` and `mcp-client` install extras, with a clear hint when one is missing (#237).
- `sellable-merchant` option reference (#235), a Dockhold deployment guide (#241) and test coverage in CI (#238).
- Dependabot now opens weekly update PRs for the root Python package and the root Dockerfiles (#202).

### Changed
- `docs/engineering/PROTOCOL_POSITION.md` now states what SELLABLE implements for ACP, AP2, UCP, x402 and NPCI UAP and what it does not, and calls the adapters ACP-style and AP2-inspired rather than implying conformance. AP2 is now maintained at the FIDO Alliance.
- The hackathon submission files moved from `docs/submission/` to `docs/archive/submission/`, with the other superseded material.
- The HANDBOOK repository map lists the protocol adapters and persistence layer, marks the negotiation, growth, upsell and chaos modules as demos whose proposals still go through the gateway, and no longer quotes a stale test count.
- ROADMAP.md groups open issues by what they do for users, and the README links to it.
- The README leads with the store check. The remaining playground walkthroughs moved to `docs/walkthroughs.md`.

### Fixed
- The reference-client interop tests now pass with version 2 of the official MCP Python SDK as well as version 1. A full stdio and Streamable HTTP purchase was checked against SDK 2.3.0; the 2.x client renamed result fields to snake_case and yields two streams instead of three, which only the tests depended on.
- The HTTP rate limit no longer trusts a client-supplied `X-Forwarded-For`. Behind a reverse proxy, set `SELLABLE_TRUSTED_PROXY_HOPS` to the number of proxies so the limit keys on the address your own proxy appended (#55).
- `search_catalog` now matches whole words, ignores attribute keys and JSON booleans, and ranks name/family matches ahead of description matches (#37, #77).
- Unused approvals now reserve budget, so two proposals cannot together exceed a mission (#46).
- `sellable-mcp config` works from a virtual environment in desktop clients (#75).
- Buyer budget ceilings are parsed exactly, and oversized amounts are capped (#220).
- Source import errors name the product that failed (#239), and a non-numeric `Content-Length` gets the standard error (#248).
- `sellable-merchant` setup mistakes (bad or missing CSV, missing WooCommerce credentials, port in use, unknown category) exit with a one-line error naming the problem instead of a traceback (#160).
- `sellable-mcp mission new` writes JSON to stdout and the signing confirmation to stderr (#154).
- CSV catalog imports accept required columns in any order, ignore extra columns and identify missing required columns (#162).
- Landing page accessibility: descriptive `aria-label`s on Copy buttons, complete ARIA tabs pattern, table caption/headers and a separate status region (#127).
- `HANDBOOK.md` showed a stale test count. It now matches `truth.json`, and `scripts/verify_readme.py` checks it (#204).

### Removed

- Python 3.10 support. It reached end of life in October 2026, and current FastAPI, uvicorn and google-genai releases need 3.11. `requires-python` is now `>=3.11` and CI tests 3.11 and 3.13 on every OS.

Thanks to @A3GlS, @Brilliancoder, @Chandan-yad, @chhayankjain, @dantebo3010, @Gauravkkaushal, @HarshitSaini111, @hunkyukang, @ItxJack, @itsapexdanav, @Jiteshhh001, @k48561276-a11y, @Kadafimuamar, @kr-subh, @mahdi-taghi, @Maziar110, @Narasimhamanam, @Pybsama, @riya-mishra10, @sameershaik22, @sapeyasapeya-create, @vashisht-k, @Vedantaware15, @XNikhil44, @Yarfer800.

## [2.3.0] - 2026-12-17

### Added
- Run `sellable-mcp demo` to check, over stdio from the installed command, that one proposal is approved and the same proposal is rejected by `R1_BUDGET` under a smaller budget signed by the user CLI, with no order placed and the audit chain verified. The release workflow runs it from the built wheel.
- Run `python scripts/ci.py` for the same checks as `make ci` on any platform, including Windows without make.
- Contributor guide: how to claim an issue, where each area lives, what review looks like; MAINTAINERS.md and a dev container.
- README "Try it in one minute" section, and `sellable-mcp --help` now shows how to start the server over stdio or HTTP.
- Test the stdio and Streamable HTTP servers with the official MCP Python SDK client (`tests/mcp/test_sdk_interop.py`): initialize, list tools, buy inside a signed mission, refuse a reused approval and verify the audit log. The merchant workflow runs it; elsewhere it is skipped when `mcp` is not installed.

### Fixed
- Use Indian digit grouping (lakh and crore) for rupee amounts in MCP responses and default mission descriptions, and keep the paise of fractional budgets in the description (#164, PR #183).
- `catalog search --limit` and `audit log --limit` refuse out-of-range values with a clear error instead of silently clamping them or printing everything (#156, PR #182).
- A test now covers the stock re-check in `place_order` (#39): of two approvals for the last units, the second is refused, stays unused and writes no `ORDER` audit entry.
- The wheel ships only the 12 `apps/api` modules the MCP server imports. It used to include 26 FastAPI demo modules that failed to import without fastapi, requests or python-dotenv. A test keeps the list in `setup.py` in step with the server's imports, and the release workflow imports every shipped module.
- `sellable-mcp config` no longer prints a `uvx` command when uv is not installed; it points the client at the Python that has the package, so a pip install works in desktop clients.
- Format API and checkout amount displays with two decimal places (`Money.format_inr()` / `:,.2f`) so paise on negotiated orders are never truncated or rounded away (#50).
- Convert rupees to paise exactly with `money_types.to_paise()`, so an observed price of "Rs 64.35" is 6435 paise, not 6434, and `/agent/run_full_mission` signs the budget in exact paise (#47).
- Discovery and product-page tests run offline against fixed listings instead of calling external shopping APIs, and the storefront check fails on an empty result (#42).

### Security
- Pin every workflow action to a commit SHA, give CI a read-only token, add Dependabot, CodeQL and OpenSSF Scorecard workflows, and attest build provenance for release files.
- Attach the signed build provenance (`sellable_mcp-<version>.intoto.jsonl`) to each GitHub release, so a download can be verified without the GitHub API, and install the release workflow's build tools from a hash-pinned requirements file.

Thanks to @flaviomartil, @HarshitSaini111, @Pybsama, @riya-mishra10.

### Fixed

## [2.2.0] - 2026-12-13

### Added
- Run `python -m mcp_server.proof` to test budget enforcement, category refusal, a simulated order, replay refusal and audit integrity without credentials.
- Start `sellable-merchant` for a private browser approval queue, SQLite history and separate agent and reviewer tokens.
- Import read-only INR inventory snapshots from CSV, WooCommerce or a Shopify development store. Shopify has fixture coverage, live verification pending.
- Use the Python client or optional LangChain, CrewAI and OpenAI Agents adapters. The TypeScript client is available in the repository.
- Explore the redesigned public playground with a one-request proof and inspectable JSON. No real payment or merchant order is created.

### Fixed
- Reject malformed baskets and duplicate SKUs, recheck stock before execution, and generate a portable PyPI-based client configuration.
- Catalog search handles simple plurals and case-insensitive categories (#70).
- Clarified local MCP client verification and documented the PyPI quickstart (#68).

Thanks to @flaviomartil, @veeda241.

## [2.1.0] - 2026-12-13

The first version on PyPI.

### Added
- `CHALLENGE.md`: the Overspend Challenge, with an issue form for attack
  ideas that needs no API key (#64).
- `examples/langchain_agent.py`: load SELLABLE's MCP tools through LangChain's
  MCP adapter and shop inside a signed mission. LangChain is optional; the
  script prints an install hint when it is missing.
- `examples/llamaindex_agent.py`: the same flow through LlamaIndex's MCP tool
  spec and a `FunctionAgent`; LlamaIndex is optional (#16).
- `sellable-mcp audit log [--limit N] [--mission ID]`: readable audit events (#19).
- `sellable-mcp config --client claude|cursor|vscode|windsurf` (#20).
- `sellable-mcp catalog search/get` (#17) and `sellable-mcp mission inspect` (#18).
- MCP setup snippets for Zed, Cline and Continue (see [client verification](mcp_server/README.md#client-verification)).

### Changed
- Keyword planner matches simple plurals ("laptops" finds a laptop) (#7).
- CI lints `mcp_server/` and `examples/` with ruff (#12).
- Removed the buildathon branding from the README and the web pages (#65).

### Fixed
- MCP `catalog search` folds simple plurals ("novels" finds a novel) and matches
  category names case-insensitively; an unknown category now lists the valid
  ones (#36).
- Report damaged MCP audit logs and refuse writes before changing local state (#41).
- The stdio server answers a request line that is valid JSON but not an object
  (a batch array, a bare string) with `-32600` instead of exiting (#27).
- `sellable-mcp mission new` refuses unknown categories, a budget that is not a
  positive number and non-positive `--hours`, instead of signing a mission that
  can never buy anything (#28).

Thanks to @Chandan-yad, @frozenxnx, @HarshitSaini111, @mikeyerke, @NAMAN-VERMA-02, @Tanya-kiet, @ZYZ666-RGB.

## [2.0.0] - 2026-11-03

Packaged for PyPI but never uploaded there. The code is the MCP server line that the
`v1.0.0` GitHub release (2026-10-26) shipped from source; this release adds
packaging and maintenance tooling around it.

### Added
- `pip install sellable-mcp` / `uvx sellable-mcp`: published package with
  project metadata, classifiers and links.
- Release workflow: a version tag builds the package, checks that the tag,
  `pyproject.toml`, the server and this changelog agree, installs the wheel in
  a clean environment, publishes through PyPI Trusted Publishing and creates
  the GitHub release from this file.
- Contributor documentation: `CONTRIBUTING.md`, `SECURITY.md`,
  `CODE_OF_CONDUCT.md`, issue and pull request templates, and `AGENTS.md`
  for coding agents.
- Automated pull request review that reads `AGENTS.md` and focuses on the
  money path.
- Evidence workflow: push a `truth/*` branch to regenerate
  `docs/generated/truth.json` on a clean runner. README numbers refreshed
  from it (618 tests passing).
- `examples/openai_tools_agent.py`: SELLABLE's MCP tools exposed as
  OpenAI-style function tools for any chat-completions agent loop.

### Already in the server (shipped with v1.0.0)
- Remote MCP over Streamable HTTP with a public sandbox; local stdio server.
- Proposals limited to `{sku, qty}`; prices and payee come from the
  server-side catalog.
- Deterministic gateway, rules R1-R12, with single-use approvals bound to the
  proposal hash and a hash-chained audit log.
- Live-LLM prompt-injection benchmark (`eval/llm_injection/`): 864 episodes,
  three models, results reproducible from the committed episodes.

[Unreleased]: https://github.com/HarshDubey23/SELLABLE/compare/v2.5.1...HEAD
[2.5.1]: https://github.com/HarshDubey23/SELLABLE/compare/v2.5.0...v2.5.1
[2.5.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.4.0...v2.5.0
[2.4.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.3.0...v2.4.0
[2.3.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/HarshDubey23/SELLABLE/compare/v1.0.0...v2.1.0
