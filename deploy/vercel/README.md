# Deploy the public sandbox

The function serves a pre-rendered copy of the repository's landing page and runs an allowlisted subset of the checked-out gateway and MCP code. Use a dedicated Vercel project with the Other framework preset. No API keys or payment credentials are needed.

From the repository root, replace `your-project.vercel.app` with the production hostname used for client snippets, then run the following with Python 3.11+ and the Vercel CLI.

```sh
python deploy/vercel/build.py your-project.vercel.app dist/sandbox --collection
cd dist/sandbox
vercel deploy --prod
```

The optional `--collection` flag fetches named boAt models and thumbnails from the existing storefront allowlist at build time. The featured prices show the build date in India. Rebuild to refresh them. If the store is unavailable, build without the flag for a search-only storefront. Preview photos and prices stay in the staged HTML, outside the Python package. Both builds require a new quote before opening a merchant cart.

Use a fresh staging directory for each deploy. Regenerate the page after editing `mcp_server/landing.html`. Confirm the home page renders, `/health` reports sandbox mode, and POST /proof returns a passing report, and the playground blocks six books and approves one on a fresh session.

Use this deployment for short demos. Each function instance has independent session files and counters. A cold start or a request routed to another instance may require a new session. Use a single persistent process for longer experiments.
