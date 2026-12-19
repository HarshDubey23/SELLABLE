# Troubleshoot SELLABLE setup

If you are not sure whether the package or the MCP client is the problem, run `sellable-mcp demo` first. It runs offline with temporary state and does not place an order. Use version 2.3.0 or newer.

## Desktop client says `spawn sellable-mcp ENOENT`

The client does not inherit the PATH from an activated terminal. For an install in a virtual environment, set the client's **command** to the absolute path of the installed executable. Use `.venv/Scripts/sellable-mcp.exe` on Windows and `.venv/bin/sellable-mcp` on macOS or Linux. Leave the arguments empty for the local stdio server. See the [client-specific config examples](../mcp_server/README.md). Do not copy their example directory literally.

If missions show up in the terminal but not in the client, check that both use the same `SELLABLE_HOME`. Restart the client after changing its configuration.

## `uvx` is missing or the client runs a different version

Pick one install method rather than mixing the two:

- **PyPI via pip:** run `python -m pip install sellable-mcp==2.3.0` in a virtual environment, then point the client at that environment's executable.
- **PyPI via uv:** run `uvx sellable-mcp@2.3.0 demo` to check the pinned release. Configure the client with the absolute path to `uvx` as the command if the client cannot find it, and use `sellable-mcp@2.3.0` as the sole argument.

A Git URL runs code from the repository rather than using that PyPI release.

## Windows shows `UnicodeEncodeError` or cannot print `₹`

In PowerShell, try running the command again in UTF-8 mode for this session:

```powershell
$env:PYTHONUTF8 = "1"
sellable-mcp demo
```

The stdio server uses UTF-8. If you see the problem only in the client, check the encoding of the client or log viewer rather than changing catalogs or prices.

## `audit verify` reports `ok: false`

Run `sellable-mcp audit verify` against the same `SELLABLE_HOME` as the failing process. A broken chain or unreadable line is reported rather than silently skipped. Give the maintainer the error and first bad sequence, if present. Preserve the original state directory; do not edit the log or restart with empty state to retry a purchase. Do not paste private audit rows or credentials into a public issue. See [the fix for damaged audit logs](https://github.com/HarshDubey23/SELLABLE/pull/62) for what the CLI reports.

## `Refusing to expose your private missions without a token`

For a private server you are using on the same computer, keep it on loopback:

```sh
sellable-mcp serve --http --host 127.0.0.1 --port 8765
```

For an intentionally remote private server, follow the [HTTP setup guide](../mcp_server/README.md) and set `SELLABLE_MCP_TOKEN` before listening on a public interface. Do not publish the token or switch private state to the public sample sandbox just to get past the error.
