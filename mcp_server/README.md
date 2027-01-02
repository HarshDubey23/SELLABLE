<!-- mcp-name: io.github.HarshDubey23/sellable -->

# SELLABLE MCP server

Run a signed shopping mission locally. From version 2.2.0 the package includes the private merchant dashboard, SQLite storage, Python client, optional framework adapters and read-only inventory imports. See the [merchant setup](https://github.com/HarshDubey23/SELLABLE/blob/main/docs/merchant.md).

```sh
python -m pip install --upgrade sellable-mcp
python -m mcp_server.proof
```

The proof runs offline with a temporary signing key. Look for one simulated order, a refused replay and a verified audit. No model, card or merchant credentials are needed.

## Check a live store

```sh
uvx sellable-mcp@latest check www.your-store.com
```

This shops a store the way an AI agent does and stops before checkout. It reports items that search lists as in stock but the cart refuses, and prices or currencies that change on the way. No account, API key or AI model. Needs 2.4.0 or newer, and 2.5.0 for WooCommerce. [Guide and limits](https://github.com/HarshDubey23/SELLABLE/blob/main/docs/store-check.md).

## Let an AI agent shop within a signed budget

[Try the browser sandbox](https://sellable-mcp.vercel.app/#try) · [Connect your client](https://sellable-mcp.vercel.app/#connect) · [Source and tests](https://github.com/HarshDubey23/SELLABLE)

Start with **Over budget**. The basket costs ₹2,094 against a ₹2,000 limit. Then try **One book** and **Simulate order** to see a simulated purchase and a blocked replay.

[Test your own catalog locally](https://github.com/HarshDubey23/SELLABLE/blob/main/examples/SHOP.md) using the repository adapter and a CSV export. The public endpoint uses sample products.

Most "agent buys things" setups hand the model a payment tool with an `amount` and a `payee`.
A single line of injected text on a product page can then become a payment instruction.
This server gives the agent no such words:

| The agent can | The agent cannot |
|---|---|
| search the catalog, read products | state a price or an amount |
| see the missions you signed | choose who gets paid |
| propose `{sku, qty}` baskets | create a mission or raise a budget |
| place an order the gateway approved, once | reuse an approval, read the signing key |

Every proposal goes through SELLABLE's deterministic gateway (rules R1–R13: budget, forbidden
and allowed categories, per-item price cap, price integrity, mission signature, expiry,
revocation, rate limit), then through a cumulative-spend and stock check. On APPROVE the agent gets a single-use approval
valid for 10 minutes, bound to the proposal hash. Every proposal, verdict and order is written to
a hash-chained audit log.

No dependencies beyond the Python standard library. Payments use a **simulated provider**:
orders are recorded locally and nothing is charged.

## Check it works, offline

`sellable-mcp demo` plays the agent by hand, with no MCP client, LLM, keys or network. In a
throwaway directory it starts this server over stdio, has the user CLI sign two missions that
differ only in budget, proposes the same basket to both, and checks that one is approved and the
other is rejected by `R1_BUDGET`, that no order was placed and that the audit chain verifies.
Your `~/.sellable` is never touched. A failure names the stage that broke.

```bash
uvx --from git+https://github.com/HarshDubey23/SELLABLE sellable-mcp demo
# or, after pip install (2.3.0 or newer): sellable-mcp demo   (Windows: .\.venv\Scripts\sellable-mcp demo)
```

## Run locally (STDIO)

Local mode runs the server process on your machine and does not depend on the hosted demo.

### Prerequisites

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/) for the one-line installation, or a local SELLABLE checkout

### Option A: run the [PyPI package](https://pypi.org/project/sellable-mcp/) with uvx

Add this configuration to the relevant MCP client. The server communicates over standard input/output (STDIO).

```json
{
  "command": "uvx",
  "args": ["sellable-mcp"]
}
```

For Cline, place it under the `mcpServers` key:

```json
{
  "mcpServers": {
    "sellable": {
      "command": "uvx",
      "args": ["sellable-mcp"]
    }
  }
}
```

### Option B: run from a local checkout

Clone the repository, create its virtual environment, and install the project:

```bash
git clone https://github.com/HarshDubey23/SELLABLE.git
cd SELLABLE
uv sync
```

Run `sellable-mcp config --client cursor` from the installed environment to
print a configuration with the absolute executable path. Substitute `claude`,
`vscode`, `windsurf`, `zed` or `cline` for other clients. If you set `SELLABLE_HOME`, the
configuration carries its absolute path so the client sees the same missions.

You can also set the executable path by hand:

`/absolute/path/to/SELLABLE/.venv/bin/sellable-mcp`

Do not copy the example path literally. Replace it with the path on your machine.

### Cline — local

Open Cline → MCP Servers → Configure MCP Servers. Add:

```json
{
  "mcpServers": {
    "sellable": {
      "command": "/absolute/path/to/SELLABLE/.venv/bin/sellable-mcp"
    }
  }
}
```

### Zed — local

Open Settings → AI → MCP Servers → Add Server → Add Local Server, or add this to your Zed settings:

```json
{
  "context_servers": {
    "sellable": {
      "command": "/absolute/path/to/SELLABLE/.venv/bin/sellable-mcp",
      "args": []
    }
  }
}
```

### Continue — local

Create `.continue/mcpServers/sellable.yaml` in your workspace:

```yaml
name: SELLABLE MCP
version: 1.0.0
schema: v1

mcpServers:
  - name: sellable
    type: stdio
    command: /absolute/path/to/SELLABLE/.venv/bin/sellable-mcp
    args: []
```

Replace the command path with your local absolute path. Switch Continue to Agent mode to use MCP tools.

### Gemini CLI - local

Run `sellable-mcp config --client gemini` and merge the printed `mcpServers` block into `~/.gemini/settings.json` (or `.gemini/settings.json` in your project). Restart Gemini CLI, then run `/mcp` to check the server is connected.

### Codex CLI - local

Run `sellable-mcp config --client codex` and add the printed TOML to `~/.codex/config.toml`:

```toml
[mcp_servers.sellable]
command = "/absolute/path/to/SELLABLE/.venv/bin/sellable-mcp"
args = []
```

Restart Codex CLI, then run `/mcp` to check the server is listed.

### Goose - local

Run `sellable-mcp config --client goose` and add the printed YAML under `extensions:` in `~/.config/goose/config.yaml`:

```yaml
extensions:
  sellable:
    name: sellable
    cmd: "/absolute/path/to/SELLABLE/.venv/bin/sellable-mcp"
    args: []
    type: stdio
    enabled: true
```

Restart Goose and check the extension is enabled. If you set `SELLABLE_HOME`, the printed snippets for all three clients carry it, so the client sees the same missions.

## Client verification

The following local configurations were checked on macOS. Tool discovery and server connection are reported separately; a green connection indicator alone does not prove that tools were discovered or invoked.

| Client | Version | Local verification |
|---|---:|---|
| Cline | 4.0.12 | 10 SELLABLE tools discovered |
| Zed | 1.28.1 | Server showed active; tool discovery and invocation not verified |
| Continue | 2.0.0 | 10 SELLABLE tools discovered |

Screenshots captured during local setup:

- [Cline](https://github.com/HarshDubey23/SELLABLE/blob/main/screenshots/cline-local-mcp.png)
- [Continue](https://github.com/HarshDubey23/SELLABLE/blob/main/screenshots/continue-local-mcp.png)

Tool discovery was verified in Cline and Continue. An actual tool invocation was not part of this verification.

### Official client documentation

- [Cline MCP documentation](https://docs.cline.bot/mcp/mcp-overview)
- [Zed MCP documentation](https://zed.dev/docs/ai/mcp)
- [Continue MCP documentation](https://docs.continue.dev/customize/deep-dives/mcp)

## Remote demo

[Try the sandbox](https://sellable-mcp.vercel.app/#try) or connect to `https://sellable-mcp.vercel.app/mcp` over Streamable HTTP. Use simulated data only. Session storage and counters are local to a Vercel function instance. If a session expires or moves to another instance, reconnect to start a fresh mission.

For longer experiments, use local STDIO or run `uvx sellable-mcp serve --http --sandbox` and open [the local demo](http://127.0.0.1:8765/).

Cline (`mcpServers`): `{"sellable":{"type":"streamableHttp","url":"https://sellable-mcp.vercel.app/mcp"}}`

Zed (`context_servers`): `{"sellable":{"url":"https://sellable-mcp.vercel.app/mcp"}}` (Zed may initiate OAuth; remote not verified.)

Continue (`.continue/mcpServers/sellable-remote.yaml`): `type: streamable-http`, `url: https://sellable-mcp.vercel.app/mcp`

Payments are simulated and the public demo is intended to provide an isolated store and a signed mission (₹2,000, books and stationery, electronics forbidden).

### Sandbox mission URL options

In `--sandbox` mode, you can customize the demo mission signed for each session by passing query parameters on the `/mcp` URL:

| Option | Default | Limits / accepted values | Outside limits or invalid value |
| --- | --- | --- | --- |
| `budget` | `2000` (rupees, ₹) | `100` to `100000` | Clamped silently to `100` or `100000` (e.g. `?budget=1e12` signs ₹1,00,000); unreadable values fall back to `2000`. |
| `hours` | `2` | `1` to `24` | Clamped silently to `1` or `24`; unreadable values fall back to `2`. |
| `category` | `books`, `stationery` | Known catalog categories (repeatable) | Unknown names are silently dropped; if none remain, falls back to `books`. |
| `forbid` | `electronics` | Known catalog categories not in `category` (repeatable) | Unknown names or categories also in `category` are silently ignored. |

Example URL:

```text
/mcp?budget=5000&category=books&hours=4
```

These URL options exist **only in the sandbox** (`--sandbox`). To sign a real mission for local or private use, run `sellable-mcp mission new`.

### Host your own remote server

```bash
# Public demo
sellable-mcp serve --http --sandbox --host 0.0.0.0 --port 8765

# Private: requests require the token
SELLABLE_MCP_TOKEN=$(openssl rand -hex 24) sellable-mcp serve --http --host 0.0.0.0 --port 8765
```

Private HTTP servers bound to a host other than `localhost` or a loopback
IP address require `SELLABLE_MCP_TOKEN` to contain at least
32 ASCII characters. Generate a token with `openssl rand -hex 24`.
This requirement does not apply to loopback bindings or `--sandbox`.

The HTTP server uses Streamable HTTP, JSON responses, one `Mcp-Session-Id` per client, and a rate limit of 90 requests per minute per IP (10 for store checks). A private server without a token answers only programs and web pages on your own computer, so a website you visit cannot use it. Set `SELLABLE_ALLOWED_ORIGINS` to a comma-separated list of addresses to choose which web pages may connect. With a token or `--sandbox`, any page may connect until you set it. Behind a reverse proxy, set `SELLABLE_TRUSTED_PROXY_HOPS` to the number of proxies in front of the server (usually `1`) so the limit applies to the client address the proxy appended to `X-Forwarded-For`; by default that header is ignored, because a client can send any value in it.

`sellable-mcp config --client vscode` (or `claude`, `cursor`, `windsurf`, `gemini`, `codex`, `goose`, `zed`, `cline`) prints the local block
for those clients.

## Run with Docker

`Dockerfile.mcp` defines two targets: `stdio` (no HTTP port or health check) and `http` (the default stage for local and hosted HTTP builds). On `v*` release tags, the `stdio` target is published for `linux/amd64` and `linux/arm64` to GitHub Container Registry as `ghcr.io/harshdubey23/sellable` with normal version tags (`:<version>`, `:<major>.<minor>`, and `:latest` for stable releases). HTTP mode remains available from the same image via command override.

### STDIO in Docker

Use the published image (replace `latest` with a specific version tag such as `2.6.0` to pin it), and mount a volume at `/home/sellable/.sellable` so missions, approvals, orders, and the audit log persist across runs:

```bash
# Build locally (optional)
docker build -f Dockerfile.mcp --target stdio -t sellable-stdio .

# Sign a mission in the persistent volume
docker run --rm -v sellable-home:/home/sellable/.sellable \
  ghcr.io/harshdubey23/sellable:latest \
  python -m mcp_server.server mission new --budget 2000 --category books --category stationery --forbid electronics --hours 24
```

MCP client configuration (STDIO):

```json
{
  "mcpServers": {
    "sellable": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-v", "sellable-home:/home/sellable/.sellable",
        "ghcr.io/harshdubey23/sellable:latest"
      ]
    }
  }
}
```

### HTTP in Docker

Override the command on the published image to run Streamable HTTP, or build the default `http` stage of `Dockerfile.mcp` locally:

```bash
# Public sandbox on port 8765 (command override on the published image)
docker run --rm -p 8765:8765 \
  ghcr.io/harshdubey23/sellable:latest \
  python -m mcp_server.server serve --http --sandbox --host 0.0.0.0 --port 8765
curl -sf http://127.0.0.1:8765/health

# Private server (requires a token with at least 32 ASCII characters)
SELLABLE_MCP_TOKEN=$(openssl rand -hex 24)
docker run --rm -p 8765:8765 \
  -e SELLABLE_MCP_TOKEN="$SELLABLE_MCP_TOKEN" \
  -v sellable-home:/home/sellable/.sellable \
  ghcr.io/harshdubey23/sellable:latest \
  python -m mcp_server.server serve --http --host 0.0.0.0 --port 8765

# Or build the default http stage locally (includes the /health HEALTHCHECK)
docker build -f Dockerfile.mcp -t sellable-http .
docker run --rm -p 8765:8765 sellable-http
```

Both stages run as the non-root `sellable` user with the Python standard library only and simulated payments.

## Environment variables

| Variable | Purpose | Default | Command or mode that reads it |
| --- | --- | --- | --- |
| `SELLABLE_HOME` | Directory for local state. Client configurations include the absolute path when set. | `~/.sellable` if unset or empty | `sellable-mcp` (stdio, local commands, private HTTP fallback) |
| `SELLABLE_MCP_QUIET` | Set to `1` to suppress HTTP request logs. | Logging enabled for any other value or when unset | `sellable-mcp serve --http` |
| `SELLABLE_LOG_FORMAT` | Set to `json` to write one JSON line per tool call to stderr with only `tool`, `decision`, `rule_id` and `ms`. Tool arguments are never logged. | Off unless set to `json` | `sellable-mcp` |
| `SELLABLE_OTEL` | Set to `1` to wrap each tool call in an OpenTelemetry span (`tool.<name>`) with `tool`, `decision`, `rule_id` and `ms` attributes. Needs the `otel` extra (`pip install "sellable-mcp[otel]"`); without it, this is a silent no-op. | Off unless set to `1` | `sellable-mcp` |
| `SELLABLE_PRIVATE_HOME` | Directory for private HTTP state. | If unset or empty, use `SELLABLE_HOME` or `~/.sellable` | `sellable-mcp serve --http` without `--sandbox` |
| `SELLABLE_SANDBOX_ROOT` | Parent directory for temporary sandbox sessions. | If unset or empty, `sellable-sandbox` under the system temporary directory | `sellable-mcp serve --http --sandbox` |
| `SELLABLE_MCP_TOKEN` | Bearer token for private HTTP requests. Private non-loopback bindings require at least 32 ASCII characters. Optional on loopback. Sandbox skips token authentication. | Empty string | `sellable-mcp serve --http` |
| `SELLABLE_ALLOWED_ORIGINS` | Comma-separated browser origins. An explicitly empty value allows only local origins, even in sandbox mode or with a token. | If unset, `*` with `--sandbox` or a nonempty MCP token, otherwise local origins only | `sellable-mcp serve --http` |
| `SELLABLE_TRUSTED_PROXY_HOPS` | Number of trusted reverse proxies for client IP detection. Must be a nonnegative integer. At zero, ignore `X-Forwarded-For`. | `0` if unset or blank | `sellable-mcp serve --http` |
| `SELLABLE_AGENT_TOKEN` | Agent access to `/mcp`. Required, at least 32 ASCII characters. | Empty string | `sellable-merchant` |
| `SELLABLE_REVIEW_TOKEN` | Operator review access. Required, at least 32 ASCII characters and different from `SELLABLE_AGENT_TOKEN`. | Empty string | `sellable-merchant` |

Embedded callers can use `with store.use_home(path):` from `mcp_server.store` to select
a directory for the current context. Set it in each worker thread. Exiting the block
restores the previous selection, including on errors. Sandbox sessions, replay and proof
use temporary stores, and `sellable-merchant` uses `--data`, without changing `SELLABLE_HOME`.

## Give the agent a mission (you, not the agent)

Missions are signed with a key that lives in `~/.sellable/key` and is never exposed as a tool:

```bash
uvx sellable-mcp mission new \
    --budget 2000 --category books --category stationery --forbid electronics --hours 24
```

Add `--max-item-price 800` to refuse any item that costs more than ₹800 for one unit, whatever the
quantity. An item at exactly ₹800 is allowed. The cap is signed with the mission and checked against
the catalog price.

Add `--confirm-over 1000` to be asked before any basket of ₹1,000 or more is placed. `place_order`
then sends an MCP `elicitation/create` request with the basket, the total and the mission, and places
the order only if you accept. If you decline or cancel, the approval stays unused. The amount is
signed with the mission.

- It is checked per basket, not against what the mission has already spent. An agent could split one
  large basket into several small ones to stay under it; the mission budget still limits the total.
- Your client must support form elicitation over stdio. With any other client, and over HTTP, the
  order is refused with `CONFIRM_UNAVAILABLE`.
- There is no separate time limit. An answer after the approval's 10 minutes is refused as expired.

Then ask your agent something like *"buy me two novels for my nephew"*. It will call
`list_missions` → `search_catalog` → `propose_purchase` → `place_order`.

Other commands: `mission list [--status active|expired|revoked|exhausted]`, `mission revoke <id>`, `orders`, `audit verify`, `config`, `demo`.

## Tools

| Tool | What it does |
|---|---|
| `search_catalog` | text search with category and max-price filters (361 products, 9 categories) |
| `get_product` | full record: price, attributes, compatibility, return policy, stock left |
| `list_categories` | categories with counts |
| `list_missions` | your signed missions with budget, spent, pending (held by unused approvals), remaining, scope, expiry |
| `propose_purchase` | `{mission_id, items:[{sku, qty}]}` → APPROVE with `approval_id`, or REJECT with rule and hint |
| `list_approvals` | `{mission_id}` → approvals not used or expired yet, with basket, amount and time left; use it when a `propose_purchase` reply was lost |
| `place_order` | `{approval_id}` → executes that basket once, at catalog prices |
| `get_order`, `list_orders` | order lookup |
| `get_policy` | the rules, in plain words |
| `verify_audit_log` | recompute the hash chain |

### Resources

Clients that support MCP resources can show this read-only context without a model turn. Each one
returns the same JSON as the matching tool.

| Resource | Same data as |
|---|---|
| `sellable://policy` | `get_policy` |
| `sellable://audit/summary` | `verify_audit_log` |
| `sellable://missions/{mission_id}` | that mission's entry in `list_missions`, including its status |

## What is tested

`tests/mcp/test_mcp_server.py` drives the server over real stdio JSON-RPC:

- the happy path, plus single-use approvals (a replayed approval is refused);
- out-of-scope, over-budget, unknown mission and unknown SKU proposals are rejected;
- cumulative spend: a second basket that would exceed the budget is rejected;
- **editing the budget in `missions.json` on disk fails the signature check (R9)**;
- a revoked mission refuses both new proposals and already-approved orders;
- editing one audit entry is detected at exactly that entry;
- no tool's input schema contains a price, amount or payee field.

## Limits, stated plainly

- The catalog is bundled demo data, and payments are simulated. Hooking a real provider means
  replacing `place_order`'s execution step. The gateway doesn't change.
- Custody is local: anything else on your machine that can read `~/.sellable/key` (for example
  another MCP server with filesystem access) could sign missions. Keep that directory private.
- The gateway stops the agent from spending outside your mission. It doesn't stop the agent from
  making a poor choice *inside* it.
