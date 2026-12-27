# Deploy the sandbox on Dockhold

[Dockhold](https://dockhold.eu/?ref=oss-sellable) runs the MCP sandbox from [`Dockerfile.mcp`](../../Dockerfile.mcp) as one always-on process with an HTTPS URL. Sessions and rate-limit counters stay in that one process, so a client keeps its session between calls. No API keys or payment credentials are needed. Orders stay simulated.

You need Node 18.19 or newer and a Dockhold account. To create one, sign in at [app.dockhold.eu](https://app.dockhold.eu/login?ref=oss-sellable).

Dockhold builds the `Dockerfile` at the root of the folder you deploy. The repository root holds the API's `Dockerfile`, so stage the MCP server in its own folder first. From the repository root, in a Unix shell:

```sh
mkdir -p dist/dockhold
rm -rf dist/dockhold/apps dist/dockhold/mcp_server
cp -R apps mcp_server server.json dist/dockhold/
cp Dockerfile.mcp dist/dockhold/Dockerfile
cd dist/dockhold
npx dockhold login
npx dockhold deploy --name mcp-sandbox --env SELLABLE_TRUSTED_PROXY_HOPS=1
```

The deploy prints the live URL. Confirm `/health` reports sandbox mode, POST /proof returns a passing report, and an MCP client connects to `https://<your-app>.dockhold.app/mcp`.

`SELLABLE_TRUSTED_PROXY_HOPS=1` makes the rate limit count each client on its own (checked on 2026-12-21). Without it, the server sees Dockhold's proxy as the client, so all clients share the limit.

To deploy a new version, run the same commands again from the repository root. You can skip `npx dockhold login`. Keep `dist/dockhold/.dockhold/`: it holds the link to your app, so the next deploy updates it instead of creating a new one.

Sessions live in the running server. A redeploy or a restart clears them, and clients start a new session.
