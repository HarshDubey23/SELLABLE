# Deploy the public sandbox

The function serves a pre-rendered copy of the repository's landing page and runs the published MCP version pinned in `requirements.txt`. Use a dedicated Vercel project with the Other framework preset. No API keys or payment credentials are needed.

From the repository root, replace `your-project.vercel.app` with the production hostname used for client snippets, then run the following with Python 3.10+ and the Vercel CLI.

```sh
python -c "from pathlib import Path; from mcp_server.http_server import landing; Path('deploy/vercel/index.html').write_text(landing('your-project.vercel.app', True), encoding='utf-8')"
cd deploy/vercel
vercel deploy --prod
```

Regenerate the page after editing `mcp_server/landing.html`. Confirm the home page renders, `/health` reports sandbox mode, and the playground blocks six books and approves one on a fresh session.

Use this deployment for short demos. Each function instance has independent session files and counters. A cold start or a request routed to another instance may require a new session. Use a single persistent process for longer experiments.
