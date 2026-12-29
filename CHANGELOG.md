# Changelog

All notable changes to SELLABLE are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). The version number is the one the
MCP server reports to clients (`mcp_server/server.py`) and the one published
on PyPI as `sellable-mcp`.

## [Unreleased]

### Added
- The store check compares the price agents get with the price on the product page, where the page has JSON-LD product data. A page it can't read or match is skipped, not reported as a problem (#254, by [ShayanMuhammad-CS](https://github.com/ShayanMuhammad-CS)).
- The attack lab has a ninth scenario, `A9_CROSS_MISSION_REPLAY`: an approval for one mission is refused under another (#205, by [Alexander683](https://github.com/Alexander683)).
- Documentation of the sandbox URL options `budget`, `hours`, `category` and `forbid` (#456, by [UtkarshSrivastav09](https://github.com/UtkarshSrivastav09)).
- `mission new --confirm-over 1000` makes `place_order` ask you in your MCP client before a basket of ₹1,000 or more is placed. The client must support form elicitation over stdio. Any other client, and HTTP, gets a refusal (#133, by [VeerbhadraMahant](https://github.com/VeerbhadraMahant)).
- `mission new --max-item-price 800` refuses any item that costs more than ₹800 for one unit, as the new gateway rule `R13_ITEM_PRICE`. When you upgrade the web API, propose open approvals again. Its health check `twelve_policy_rules_registered` is now called `policy_rules_registered` (#144, by [BlaZe08-Dev](https://github.com/BlaZe08-Dev)).
- The web API can use Stripe in test mode with `PAYMENT_PROVIDER=stripe`. It refuses a live key at startup, and Razorpay stays the default. Stripe webhooks are not supported yet, and purchases are refused when the account has more than 500 other PaymentIntents (#141, by [Aniketchavan7](https://github.com/Aniketchavan7)).
- `sellable-mcp check --browser` opens the checkout page of the first accepted cart and checks that the product is in it. It needs Playwright and never fills in a form or clicks a button (#255, by [Akshit926](https://github.com/Akshit926)).
- Optional JSON logs (`SELLABLE_LOG_FORMAT=json`) and OpenTelemetry spans (`SELLABLE_OTEL=1`, with the `otel` extra) for each MCP tool call. They never contain the arguments (#121, by [ShashankS1011](https://github.com/ShashankS1011)).
- `sellable-merchant --version` and `sellable-replay --version` (#501, by [yashdagar56](https://github.com/yashdagar56)).

### Changed
- Order review in Cart Lab says what is wrong with a row, such as an unknown SKU or a missing quantity, instead of one message for every mistake (#459, by [Alexander683](https://github.com/Alexander683)).
- Cart Lab reads the columns of a catalog CSV by name, so they can be in any order and extra ones are ignored. It names a missing column (#404, by [Akshit926](https://github.com/Akshit926)).
- `mission new` refuses a budget over ₹1,00,00,00,000 or a lifetime over 720 hours, the limits that `sellable-merchant` already had (#159, by [kushagraks-io](https://github.com/kushagraks-io)).
- `mission new` refuses a budget with more than two decimals instead of rounding it (#453, by [Akash-C17](https://github.com/Akash-C17)).
- `mission new` refuses an `--intent` of more than 500 characters (#489, by [Akash-C17](https://github.com/Akash-C17)).
- `check --country` refuses a code that is not a country, such as `UK`. Use `GB` for the United Kingdom (#395, by [zhuzihao0912-ui](https://github.com/zhuzihao0912-ui)).
- `catalog search --max-price` accepts amounts such as `₹1,299` and refuses a negative one (#488, by [yashdagar56](https://github.com/yashdagar56)).
- A catalog CSV in Cart Lab accepts prices such as `₹1,299` and `₹1,29,999.50` in `price_inr` (#476, by [ayushdwivedi-stack](https://github.com/ayushdwivedi-stack)).
- Cart Lab says which value is wrong in a catalog row (#478, by [Aman-Dev101](https://github.com/Aman-Dev101)).
- Cart Lab says what is wrong with an agent's cart proposal, such as an unknown SKU or a quantity out of range (#491, by [vaibhav-162006](https://github.com/vaibhav-162006)).
- `sellable-replay` says which field or item of a cart file is wrong (#497, by [yashdagar56](https://github.com/yashdagar56)).
- The merchant review page says why a decision was refused, such as an expired or already ordered purchase (#498, by [Ayush-0247](https://github.com/Ayush-0247)).

### Fixed
- The Python and TypeScript merchant clients refuse an endpoint with a password, query or fragment (#454, by [imanhaikal](https://github.com/imanhaikal)).
- CSV errors in Cart Lab name the row that a spreadsheet shows, also after a blank line (#458, by [imanhaikal](https://github.com/imanhaikal)).
- Order review in Cart Lab accepts an orders CSV with empty rows, empty columns at the end or capitals in the header (#457, by [Alexander683](https://github.com/Alexander683)).
- The merchant service says what is wrong with a request, such as invalid JSON or a missing field, instead of `already decided request` (#437, by [aarush1601](https://github.com/aarush1601)).
- The merchant service answers deeply nested JSON with `Invalid JSON` instead of dropping the connection (#473, by [Alexander683](https://github.com/Alexander683)).
- The MCP tools `propose_purchase`, `place_order` and `get_order` ignore spaces around an ID (#450, by [Alexander683](https://github.com/Alexander683)).
- Catalog search finds hyphenated names without the hyphen: `tshirt` finds a `T-Shirt` (#480, by [ayushdwivedi-stack](https://github.com/ayushdwivedi-stack)).
- A folder check with `sellable-replay` includes files that end in `.JSON` (#479, by [Alexander683](https://github.com/Alexander683)).
- Cart Lab skips empty rows in a catalog CSV (#477, by [Aman-Dev101](https://github.com/Aman-Dev101)).
- `mission new` names the option when `--category` or `--forbid` is empty (#499, by [faizmd26](https://github.com/faizmd26)).
- The Python clients say that `sellable-merchant` is not running instead of showing a system error (#500, by [Ayush-0247](https://github.com/Ayush-0247)).
- The store check page tells a connection problem from a timeout and from an error on SELLABLE's side (#502, by [vaibhav-162006](https://github.com/vaibhav-162006)).
- The MCP and merchant HTTP servers start without a reverse DNS lookup, which could take many seconds (#407, by [Meenu55](https://github.com/Meenu55)).
- The MCP and merchant HTTP servers answer an unsupported method with JSON and, for a known path, status 405 and an `Allow` header (#452, by [kushagraks-io](https://github.com/kushagraks-io)).

## [2.6.0] - 2026-12-28

### Added
- `examples/anthropic_tools_agent.py`: SELLABLE's MCP tools in a manual tool-use loop on the
  Anthropic Messages API, with scripted tests that need no API key. The SDK is optional.
- `sellable-mcp catalog search --cursor` prints the next page of results. An invalid cursor exits with code 1 (#275, by [haseeb786-code](https://github.com/haseeb786-code)).
- `sellable-mcp config --client` prints ready-made settings for Gemini CLI, Codex CLI and Goose (#140, by [zaiduuxd](https://github.com/zaiduuxd)).
- `sellable-mcp config --client` also supports Zed and Cline (#158, by [priyanshusharan-cmd](https://github.com/priyanshusharan-cmd)).
- `sellable-mcp config --client vscode` prints a `code --add-mcp` command you can copy. It goes to stderr, so stdout is still only JSON (#139, by [Thisismeyassine](https://github.com/Thisismeyassine)).
- `sellable-mcp doctor` checks your installation: the package version, `SELLABLE_HOME`, the signing key, your missions and the audit log. It exits with code 1 when a check fails (#150, by [chintamahathi](https://github.com/chintamahathi)).
- `sellable-mcp catalog categories` lists each category with its number of products (#328), and `sellable-mcp orders get <order_id>` shows a single simulated order (#329, both by [leofratu](https://github.com/leofratu)).
- `sellable-merchant` imports a CSV with prices in rupees in a `price_inr` column. A file that has both `price_inr` and `price_paise` is refused (#285, by [haseeb786-code](https://github.com/haseeb786-code)).
- A `shop-within-mission` prompt that guides an agent from picking a mission to placing the order, with an optional goal and mission ID (#135, by [Meenu55](https://github.com/Meenu55)).
- Human-readable titles for all MCP tools (#102, by [Meenu55](https://github.com/Meenu55)).
- The Python and TypeScript clients can propose a basket with several items in one call. They also gain methods for reading a product, an order, the categories and the policy (#108, by [Meenu55](https://github.com/Meenu55)).
- A Google ADK example agent that shops through SELLABLE over stdio, with an offline test (#137, by [Meenu55](https://github.com/Meenu55)).
- Merchant setup commands for bash and zsh (#115, by [zaiduuxd](https://github.com/zaiduuxd)).
- A [guide to reading a store check report](docs/store-check-report-guide.md) (#321), a [record to fill in as evidence](docs/store-check-evidence-record.md) (#320) and a [support page](SUPPORT.md) (#319, all by [zaiduuxd](https://github.com/zaiduuxd)).
- Ruff checks the whole repository, and pre-commit hooks run it together with the README check (#128, by [Meenu55](https://github.com/Meenu55)).
- `sellable-replay` can check a folder of cart files in one run and prints a summary (#173).
- The Cart replay Action has outputs, `matched`, `decision`, `total_paise` and `result_json`, that later steps of a workflow can use (#148).
- The `price_inr` column of a merchant CSV accepts prices such as `₹1,299` and `1,29,999.50`. A misplaced comma, as in `0,500`, is refused (#387, by [Aniketchavan7](https://github.com/Aniketchavan7)).
- Both Python clients and the TypeScript client can filter a search by category, maximum price and number of results, and list the orders of one mission (#403, by [Princeg0210](https://github.com/Princeg0210)).
- A table of all `SELLABLE_` environment variables (#408, by [surya57596](https://github.com/surya57596)).
- Checkout Studio says how many times the agent called `place_order`, also in the downloaded result (#430, by [flaviomartil](https://github.com/flaviomartil)).
- `--budget` of `mission new` and `sellable-merchant` accepts amounts such as `₹2,000` and `1,00,000`. A misplaced comma is refused (#436, by [BlaZe08-Dev](https://github.com/BlaZe08-Dev)).

### Changed
- The HTTP server speaks HTTP/1.1, so a client can reuse one connection for several requests (#104, by [Meenu55](https://github.com/Meenu55)).
- The server reads its version from the package, so the HTTP header and the setup page no longer show an old one. The documented install commands are up to date, and a test checks them (#113, by [Meenu55](https://github.com/Meenu55)).
- The merchant review page names the order on each Approve and Deny button for screen readers, moves keyboard focus to the result and has clearer input borders (#126, by [Meenu55](https://github.com/Meenu55)).
- Both Docker images run as a non-root user and have a health check. On Linux, a data folder that an older container created as root may need a new owner (#118, by [Meenu55](https://github.com/Meenu55)).
- CI runs once per commit: only `main` runs on push, so a branch with a pull request no longer runs every job twice, and a new commit on a pull request cancels the older run of that pull request (#413, by [A2wkiller](https://github.com/A2wkiller)).
- When stock is short, the refusal lists how many you asked for and how many are left for each product (#397, by [kali-37](https://github.com/kali-37)).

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
- `sellable-mcp serve --help` prints the options, and `--host`, `--port` or `--sandbox` without `--http` is an error. The server used to ignore them and start on stdio (#269, by [leofratu](https://github.com/leofratu)).
- `mission new` accepts a category in any letter case and stores the catalog's spelling (#153, by [haseeb786-code](https://github.com/haseeb786-code)).
- `mission new` accepts a category with spaces around it (#342, by [gracelei1001-beep](https://github.com/gracelei1001-beep)).
- `mission new` refuses a category that is both allowed and forbidden (#129) and a lifetime shorter than one second (#327, both by [wanwujiehuyi-web](https://github.com/wanwujiehuyi-web)).
- `mission new` refuses a budget or lifetime that is too large to convert, instead of printing a traceback (#351, by [kali-37](https://github.com/kali-37)).
- `mission new` uses the default intent when `--intent` contains only spaces (#338), `audit log --mission` refuses a blank ID (#339) and `catalog get` says when the SKU is missing (#340, all by [Rewaskc02-lang](https://github.com/Rewaskc02-lang)).
- `mission revoke` can be repeated safely and reports an unknown mission on stderr (#130, by [AryanCodes352](https://github.com/AryanCodes352)).
- `mission inspect` and `mission revoke` ignore spaces around the mission ID (#354) and say when it is missing (#353, both by [jay23606](https://github.com/jay23606)).
- `orders --mission` and `audit log --mission` exit with code 1 for a mission that does not exist. They used to print an empty list (#326, by [Meenu55](https://github.com/Meenu55)).
- `orders get` says when the order ID is missing (#355), and `config --client` accepts a name in any letter case (#409, both by [A2wkiller](https://github.com/A2wkiller)).
- A `SELLABLE_HOME` that points to a file is reported in one line instead of a traceback (#352, by [aaryankasaudhan91-dev](https://github.com/aaryankasaudhan91-dev)).
- A folder in place of `audit.jsonl` or the `key` file is reported in one line instead of a traceback (#358, by [jay23606](https://github.com/jay23606)).
- A store file that is valid JSON but not an object is reported by name instead of with a traceback (#357, by [chintamahathi](https://github.com/chintamahathi)).
- A wrong token with a non-ASCII letter gets a 401 answer. The HTTP server used to drop the connection (#278, by [blazze-dev](https://github.com/blazze-dev)).
- The Python and TypeScript clients include the server's own message when a request fails (#107, by [Meenu55](https://github.com/Meenu55)).
- The store check accepts an address with a default port and says when an address contains a space (#330, by [Meenu55](https://github.com/Meenu55)).
- The store check says that only http and https work when an address uses another scheme (#356, by [sri-ijan](https://github.com/sri-ijan)).
- `check --country` accepts a code with spaces around it (#341, by [gracelei1001-beep](https://github.com/gracelei1001-beep)).
- A shared store check link keeps its country when the code is in lower case or not in the list (#284, by [Aaqibhafeezkhan](https://github.com/Aaqibhafeezkhan)).
- `sellable-merchant` matches categories in any letter case (#343, by [Rewaskc02-lang](https://github.com/Rewaskc02-lang)).
- `sellable-merchant` gives a clear error for a port number that is out of range (#324, by [honeysharma2008](https://github.com/honeysharma2008)).
- The screenshots in the package README also load on PyPI (#114, by [zaiduuxd](https://github.com/zaiduuxd)).
- `sellable-merchant` ignores spaces around the categories in `--allow` and `--forbid` (#390) and counts a repeated one once (#391, both by [leofratu](https://github.com/leofratu)). A data folder that was created with a repeated category does not open any more, so start with a new folder.
- `sellable-merchant` accepts CSV column names in capitals or with spaces around them, and says when the file is empty. Two columns with the same name are refused (#385, by [CtrlAltDefeat21](https://github.com/CtrlAltDefeat21)).
- `sellable-mcp check` says that the store address is missing when it is empty (#394, by [leofratu](https://github.com/leofratu)).
- `orders get`, `orders --mission` and `audit log --mission` ignore spaces around the ID (#393, by [A2wkiller](https://github.com/A2wkiller)).
- `sellable-mcp serve --http` refuses a `SELLABLE_TRUSTED_PROXY_HOPS` value that is not a whole number (#399, by [A2wkiller](https://github.com/A2wkiller)).
- `sellable-mcp serve --http` can listen on IPv6 addresses, and treats every loopback address, such as `::1`, like `127.0.0.1` (#400, by [Aniketchavan7](https://github.com/Aniketchavan7)).
- `Client` and `AsyncClient` give the same error for the same problem, and the token does not appear in it (#402, by [Aniketchavan7](https://github.com/Aniketchavan7)).
- The website endpoints answer 403 to a blocked origin without counting it towards the rate limit, and a 429 answer includes `Retry-After` (#398, by [kushagraks-io](https://github.com/kushagraks-io)).
- A price with a huge exponent in a store import, such as `1e999999`, gives the usual price error (#125, by [25bai71128](https://github.com/25bai71128)).
- The merchant service says what is wrong with a refused request. It sends `Allow` for `GET /mcp`, `WWW-Authenticate` with a 401 and 413 for a body over 64 KB (#392, by [AryanCodes352](https://github.com/AryanCodes352)).
- A wrong cell in a merchant CSV names its row and column, and spaces around `stock` and `price_paise` are ignored (#388, by [yashdagar56](https://github.com/yashdagar56)).
- `propose_purchase` says which field is wrong when it refuses a request (#396), and `sellable-merchant` explains a missing CSV file, a folder in its place and a file given as `--data` (#435, both by [anshpratapsinghtomar02](https://github.com/anshpratapsinghtomar02)).
- The merchant review page opened as `localhost` names the address to open instead of showing a blank page (#438, by [anshpratapsinghtomar02](https://github.com/anshpratapsinghtomar02)).

### Security
- `sellable-mcp serve --http` on an address other than `127.0.0.1` or `localhost` needs a token of at least 32 ASCII characters. If yours is shorter, create a new one with `openssl rand -hex 24` before you upgrade (#331, by [mourya-2007](https://github.com/mourya-2007)).
- `sellable-mcp check` refuses a store address with a user name or password without printing them (#432, by [aplatogg](https://github.com/aplatogg)).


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

[Unreleased]: https://github.com/HarshDubey23/SELLABLE/compare/v2.6.0...HEAD
[2.6.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.5.1...v2.6.0
[2.5.1]: https://github.com/HarshDubey23/SELLABLE/compare/v2.5.0...v2.5.1
[2.5.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.4.0...v2.5.0
[2.4.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.3.0...v2.4.0
[2.3.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/HarshDubey23/SELLABLE/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/HarshDubey23/SELLABLE/compare/v1.0.0...v2.1.0
