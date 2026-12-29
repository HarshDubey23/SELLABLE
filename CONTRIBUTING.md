# Contributing to SELLABLE

Thanks for helping. SELLABLE is a safety layer that sits between an AI agent
and money, so the bar for changes to the money path is high and the bar for
everything else is low. Docs fixes, new tests, MCP client setup notes,
examples for other agent frameworks and bug reports are all welcome.

## Start here

Try [the live check](https://sellable-mcp.vercel.app/#proof) before setting up a development environment.
For the same scenario offline, run `python -m mcp_server.proof` at the repository root.
Look for `"passed": true` and one simulated order. [First-run feedback](https://github.com/HarshDubey23/SELLABLE/issues/63) is welcome even if you never write code.

- Issues labelled [`good first issue`](https://github.com/HarshDubey23/SELLABLE/labels/good%20first%20issue)
  are scoped to one area and avoid the money path.
- Found a way to make the agent move money it shouldn't? That is a security
  issue: follow [SECURITY.md](SECURITY.md) instead of opening a public issue.
- For anything bigger than a bug fix, open an issue first so we can agree on
  the approach before you spend time on it.

## Find something to work on

1. Pick an issue labelled [`good first issue`](https://github.com/HarshDubey23/SELLABLE/labels/good%20first%20issue)
   (one area, no money path) or [`help wanted`](https://github.com/HarshDubey23/SELLABLE/labels/help%20wanted)
   (bigger, or needs a design note first).
2. Check that no open pull request already links to it.
3. Comment that you are taking it, then start. You don't need to wait to be
   assigned. One person per issue. If a claimed issue has no pull request or
   update after 7 days, anyone may pick it up.
4. Questions about the approach belong on the issue, before the code.

## Winter of Code (WOCS & SWoC) contributors

If you are contributing through Winter of Code Social (WOCS) 2026 or Social Winter of Code (SWoC) Season 7:

1. Pick an unassigned issue labelled `good first issue` that has no open pull request.
2. Comment on the issue to get assigned before you start.
3. Follow the setup steps below and run `python scripts/ci.py` locally.
4. Open a focused pull request that references `Fixes #<issue-number>`.

For WOCS, the `wocs` label plus a level label (`level 1`, `level 2`, or `level 3`) is applied before merge. Please avoid typo-only or bulk automated pull requests.

## Set up

Python 3.11 or newer. Node 22 only if you touch `sdk/typescript`.

```bash
git clone https://github.com/<your-fork>/SELLABLE.git
cd SELLABLE
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r apps/api/requirements.txt -r apps/api/requirements-dev.txt
python scripts/ci.py               # same steps as `make ci`, no make needed
```

For optional local checks, run `python -m pip install pre-commit` and
`pre-commit install` in the activated development environment. The hooks use
that environment's Python and Ruff. Run `pre-commit run --all-files` to
lint the repository and verify the README without committing.

On macOS and Linux, `make install` and `make ci` do the same thing.
Prefer a ready environment? Open the repository in a GitHub Codespace or a
VS Code dev container; `.devcontainer/` installs everything on first start.

`python run.py` boots the full app with no keys at all (simulated payments,
scripted merchants). The MCP server alone needs nothing beyond the standard
library: `pytest -q tests/mcp`.
`python -m mcp_server.server demo` (or `sellable-mcp demo` once installed) runs the
keyless end-to-end check in a few seconds; if it fails on your machine, that is a bug worth
reporting with the line it prints.

## Where things live

| Area | What it is | Fast check | Care needed |
|---|---|---|---|
| `mcp_server/` | MCP server, CLI, merchant service, Python client, framework adapters. Standard library only. | `pytest -q tests/mcp` | `store.py` is money path |
| `apps/api/gateway/` | Pure policy engine, rules R1-R12 | `pytest -q tests/gateway tests/invariants` | High: read AGENTS.md first |
| `apps/api/` (rest) | FastAPI app, approvals, execution, webhooks, audit | `pytest -q` | High near `approval.py`, `execution*.py`, `webhook/`, `audit/` |
| `sdk/typescript/` | TypeScript client | `cd sdk/typescript && npm ci && npm run build` | Low |
| `examples/`, `docs/` | Examples and guides | `pytest -q tests/mcp tests/test_docs_do_not_drift.py` | Low |
| `eval/` | Benchmarks and the prompt-injection evaluation | see `eval/` READMEs | Results must come from runs |

## Before you open a pull request

1. `make ci` (or `python scripts/ci.py`) passes. It runs what CI runs, in the same order.
2. New behaviour has a test. For anything near money, test the refusal path
   as well as the happy path.
3. Don't commit `docs/generated/truth.json`, the README counts or
   `CHANGELOG.md`. The maintainer regenerates the first two on `main` before
   each release and adds your CHANGELOG line, with your handle, when merging.
   Put that line in the pull request description instead. This keeps pull
   requests from conflicting with each other.
4. Read the invariants in [AGENTS.md](AGENTS.md). A change that breaks one of
   them will not be merged, however useful it is otherwise.

Keep pull requests small and focused; one change per PR is easiest to review.
Every PR gets an automated review comment plus a human review.

## What review looks like

- Most pull requests from contributors have been merged within a day. If three
  days pass with no reply, comment on the pull request to bring it back up.
- The first time you contribute, CI waits until a maintainer approves the run.
  You don't need to do anything.
- Reviews check, in order: the AGENTS.md invariants, the refusal path for
  anything near money, tests for changed behaviour, then readability.
- Changes are merged with a squash merge. Your commit message becomes the
  title of the squashed commit, so keep it imperative and specific.
- Contributors are credited in the CHANGELOG entry for the release that ships
  their change.

## Using AI tools

You may use AI coding tools. Say so in the pull request: which tool, which
parts it wrote, and how you checked them. You are responsible for every line
you submit, so read and run it before you open the pull request. Pull requests
that look generated and unchecked (wrong file paths, invented APIs, tests that
don't run) will be closed.

See [MAINTAINERS.md](MAINTAINERS.md) for who reviews and how decisions are made.

## Areas that need extra care

`apps/api/gateway/`, `approval.py`, `execution*.py`, `razorpay_client.py`,
`webhook/`, `mandates/`, `audit/` and `mcp_server/store.py`. Changes here need
a clear explanation of why the change is safe, and tests that would fail if it
were not.

## Code of conduct

Everyone taking part agrees to the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

By contributing you agree that your contributions are licensed under the
[MIT License](LICENSE).

## Browser tests (`PLAYWRIGHT_CHANNEL`)

If Playwright's Chromium download is unavailable, set `PLAYWRIGHT_CHANNEL=msedge` or `PLAYWRIGHT_CHANNEL=chrome` to reuse an installed browser (in PowerShell: `$env:PLAYWRIGHT_CHANNEL = "msedge"`). On GitHub Actions, missing browsers still fail instead of skipping.
