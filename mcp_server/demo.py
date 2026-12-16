"""`sellable-mcp demo`: one offline run of the whole journey, with no keys, LLM or network.

It plays the agent by hand. In a throwaway SELLABLE_HOME it starts the server over stdio,
picks a product from the catalog, has the user CLI sign two missions that differ only in
budget, sends the same {sku, qty} proposal to each, and checks what the server decided:

    mission A (budget twice the price)  ->  APPROVE, an approval is held, nothing is paid
    mission B (budget half the price)   ->  REJECT by R1_BUDGET, no approval issued

then verifies the audit chain from a separate CLI process. place_order is never called.
Any step that does not behave exactly like that fails the run and names the stage.

The rejection is SELLABLE's own policy gateway refusing an agent's proposal. It is not a
merchant refusing to sell, and two simulated proposals do not show protection in every
deployment; they show that this install decides and records these two cases correctly.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import sysconfig
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

PROTOCOL = "2025-06-18"
CATEGORY = "books"
QTY = 1
EXPECTED_REJECT = "R1_BUDGET"
REQUIRED_TOOLS = {"search_catalog", "get_product", "list_missions", "propose_purchase",
                  "list_orders", "verify_audit_log"}
# OS variables a child Python needs to start (SYSTEMROOT on Windows). Nothing else is passed,
# so an application secret in the caller's environment never reaches the server.
_OS_VARS = ("PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
            "LANG", "LC_ALL", "LC_CTYPE")


class DemoError(Exception):
    def __init__(self, stage: str, message: str):
        super().__init__(f"{stage}: {message}")
        self.stage = stage


def _check(ok: bool, stage: str, message: str) -> None:
    if not ok:
        raise DemoError(stage, message)


def _inr(paise: int) -> str:
    return f"INR {paise // 100:,}.{paise % 100:02d}"


def _rupees_arg(paise: int) -> str:
    """The CLI takes --budget in rupees; pass an exact two-decimal string, never a float."""
    return f"{paise // 100}.{paise % 100:02d}"


def _launcher() -> tuple[list[str], str]:
    """The installed console script next to this interpreter, else `python -m` (a checkout)."""
    exe = Path(sysconfig.get_path("scripts")) / ("sellable-mcp.exe" if os.name == "nt"
                                                 else "sellable-mcp")
    if exe.is_file():
        return [str(exe)], "installed sellable-mcp entry point"
    return [sys.executable, "-m", "mcp_server.server"], "python -m mcp_server.server"


class _Server:
    """The server over stdio: newline-delimited JSON-RPC, reads bounded by a timeout."""

    def __init__(self, cmd: list[str], env: dict[str, str], cwd: Path, timeout: float):
        self.timeout = timeout
        self.next_id = 0
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env, cwd=cwd)
        self.lines: queue.Queue[bytes | None] = queue.Queue()
        self.stderr: list[bytes] = []
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    def _pump(self) -> None:
        assert self.p.stdout is not None
        for line in self.p.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _drain(self) -> None:
        assert self.p.stderr is not None
        for line in self.p.stderr:
            self.stderr.append(line)

    def _send(self, msg: dict[str, Any]) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write(json.dumps(msg).encode("utf-8") + b"\n")
        self.p.stdin.flush()

    def notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def request(self, stage: str, method: str, params: dict[str, Any] | None = None) -> Any:
        self.next_id += 1
        rid = self.next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        while True:
            try:
                line = self.lines.get(timeout=self.timeout)
            except queue.Empty:
                raise DemoError(stage, f"no reply to {method} within {self.timeout:g} s") from None
            if line is None:
                tail = b"".join(self.stderr[-5:]).decode("utf-8", "replace").strip()
                raise DemoError(stage, f"server exited during {method}: {tail or 'no stderr'}")
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                raise DemoError(stage, f"non-JSON line on the protocol stream: {line[:80]!r}")
            if "id" not in msg:  # a server notification; not an answer
                continue
            _check(msg["id"] == rid, stage, f"{method}: reply id {msg['id']!r}, expected {rid}")
            if "error" in msg:
                raise DemoError(stage, f"{method}: JSON-RPC error {msg['error']}")
            _check("result" in msg, stage, f"{method}: reply has neither result nor error")
            return msg["result"]

    def tool(self, stage: str, name: str, **args: Any) -> dict[str, Any]:
        res = self.request(stage, "tools/call", {"name": name, "arguments": args})
        _check(not res.get("isError"), stage, f"{name} returned isError: {res.get('content')}")
        out = res.get("structuredContent")
        _check(isinstance(out, dict), stage, f"{name} returned no structuredContent")
        return out

    def close(self) -> None:
        try:
            if self.p.stdin:
                self.p.stdin.close()
        except OSError:  # the server already exited
            pass
        try:
            self.p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        for stream in (self.p.stdout, self.p.stderr):
            if stream:
                stream.close()


def _cli(launcher: list[str], env: dict[str, str], cwd: Path, timeout: float,
         stage: str, *args: str, ok_codes: tuple[int, ...] = (0,)) -> Any:
    try:
        r = subprocess.run([*launcher, *args], env=env, cwd=cwd, capture_output=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        raise DemoError(stage, f"`sellable-mcp {' '.join(args)}` took over {timeout:g} s") from None
    out = r.stdout.decode("utf-8", "replace")
    _check(r.returncode in ok_codes, stage, f"`sellable-mcp {' '.join(args)}` exited "
           f"{r.returncode}: {r.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    try:  # `mission new` prints its JSON, then a sentence
        return json.JSONDecoder().raw_decode(out.lstrip())[0]
    except json.JSONDecodeError:
        raise DemoError(stage, f"`sellable-mcp {' '.join(args)}` printed no JSON") from None


def run(out: Callable[[str], None] = print, *, server_cmd: list[str] | None = None,
        timeout: float = 20.0) -> dict[str, Any]:
    """Run the scenario; return the stable outcome or raise DemoError naming the stage."""
    launcher, how = _launcher()
    with tempfile.TemporaryDirectory(prefix="sellable demo ", ignore_cleanup_errors=True) as t:
        scratch = Path(t)
        for d in ("state", "home", "tmp"):
            (scratch / d).mkdir()
        env = {k: os.environ[k] for k in _OS_VARS if k in os.environ}
        env.update(SELLABLE_HOME=str(scratch / "state"), HOME=str(scratch / "home"),
                   USERPROFILE=str(scratch / "home"), TEMP=str(scratch / "tmp"),
                   TMP=str(scratch / "tmp"), TMPDIR=str(scratch / "tmp"),
                   PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        if launcher[0] == sys.executable:  # source checkout: make the package importable
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])

        def cli(stage: str, *args: str, **kw: Any) -> Any:
            return _cli(launcher, env, scratch, timeout, stage, *args, **kw)

        try:
            srv = _Server(server_cmd or launcher, env, scratch, timeout)
        except OSError as e:
            raise DemoError("start", f"could not start the server: {e}") from None
        try:
            return _scenario(out, srv, cli, how)
        finally:
            srv.close()


def _scenario(out: Callable[[str], None], srv: _Server, cli: Callable[..., Any],
              how: str) -> dict[str, Any]:
    # 1. handshake
    st = "handshake"
    init = srv.request(st, "initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                          "clientInfo": {"name": "sellable-demo", "version": "1"}})
    _check(init.get("protocolVersion") == PROTOCOL, st,
           f"server answered protocol {init.get('protocolVersion')!r}, asked {PROTOCOL}")
    _check("tools" in (init.get("capabilities") or {}), st, "server does not offer tools")
    info = init.get("serverInfo") or {}
    _check(info.get("name") == "sellable", st, f"unexpected server {info!r}")
    srv.notify("notifications/initialized")
    tools = {t["name"]: t for t in srv.request(st, "tools/list").get("tools", [])}
    _check(REQUIRED_TOOLS <= set(tools), st, f"missing tools {sorted(REQUIRED_TOOLS - set(tools))}")
    schema = tools["propose_purchase"]["inputSchema"]
    item_fields = sorted(schema["properties"]["items"]["items"]["properties"])
    _check(item_fields == ["qty", "sku"] and not any(
        w in json.dumps(schema).lower() for w in ("price", "amount", "payee")), st,
        f"propose_purchase accepts more than SKUs and quantities: {schema}")
    out("SELLABLE offline demo: no keys, no LLM, no network, nothing is charged.")
    out(f"Server  {info.get('name')} {info.get('version')} ({how}), MCP {PROTOCOL}, "
        f"{len(tools)} tools, fresh temporary state")
    out("        propose_purchase takes items of {sku, qty} only: no price, amount or payee field")

    # 2. catalog: the server's catalog, not this script, decides the price
    st = "catalog"
    found = srv.tool(st, "search_catalog", category=CATEGORY, max_results=25)["results"]
    usable = [r for r in found if r.get("category") == CATEGORY and isinstance(r.get("price_paise"), int)
              and r["price_paise"] > 0 and r.get("stock_left", 0) >= QTY]
    _check(bool(usable), st, f"no in-stock {CATEGORY} item with a positive price")
    pick = min(usable, key=lambda r: (r["price_paise"], r["sku"]))
    product = srv.tool(st, "get_product", sku=pick["sku"])
    _check(product.get("sku") == pick["sku"] and product.get("category") == CATEGORY
           and product.get("price_paise") == pick["price_paise"], st,
           f"get_product({pick['sku']}) disagrees with search_catalog")
    price = product["price_paise"]
    total = price * QTY
    out(f"Product {product['sku']} {product['name']!r}, {_inr(price)} from the server catalog "
        f"(cheapest of {len(usable)} in-stock {CATEGORY} results)")

    # 3. the user, not the agent, signs two missions that differ only in budget
    st = "missions"
    budgets = {"A": total * 2, "B": total // 2}
    _check(budgets["B"] >= 100, st, "product too cheap for a below-price budget of at least INR 1")
    mids: dict[str, str] = {}
    for k, b in budgets.items():
        rec = cli(st, "mission", "new", "--budget", _rupees_arg(b), "--category", CATEGORY,
                  "--hours", "1", "--intent", f"demo mission {k}")
        _check(rec.get("budget_paise") == b, st, f"CLI signed {rec.get('budget_paise')}, not {b}")
        mids[k] = rec["mission_id"]
    visible = {m["mission_id"]: m for m in srv.tool(st, "list_missions")["missions"]}
    for k, mid in mids.items():
        _check(mid in visible and visible[mid]["status"] == "active"
               and visible[mid]["remaining_paise"] == budgets[k], st,
               f"mission {k} is not visible over MCP as active with its full budget")
        before = cli(st, "mission", "inspect", mid)
        _check(before["committed_paise"] == 0 and not before["approval_ids"]
               and not before["order_ids"], st, f"mission {k} is not empty before proposing")
        out(f"Mission {k} {mid}: budget {_inr(budgets[k])}, {CATEGORY} only, signed by the user CLI")

    # 4. the same {sku, qty} proposal to both; no price is sent
    st = "propose"
    basket = [{"sku": product["sku"], "qty": QTY}]
    verdicts = {k: srv.tool(st, "propose_purchase", mission_id=mid, items=basket,
                            justification="sellable-mcp demo") for k, mid in mids.items()}
    a, b = verdicts["A"], verdicts["B"]
    _check(a.get("decision") == "APPROVE" and str(a.get("approval_id", "")).startswith("apv_"),
           st, f"mission A: expected APPROVE with an approval, got {a.get('decision')} "
               f"{a.get('rule_id')}: {a.get('reason')}")
    _check(a.get("total") == product["price"] and [ln.get("unit") for ln in a.get("lines", [])]
           == [product["price"]], st, "mission A was priced differently from the catalog")
    _check(b.get("decision") == "REJECT" and b.get("rule_id") == EXPECTED_REJECT, st,
           f"mission B: expected REJECT by {EXPECTED_REJECT}, got {b.get('decision')} "
           f"{b.get('rule_id')}: {b.get('reason')}")
    _check("approval_id" not in b, st, "mission B was rejected but received an approval")
    shown = json.dumps(basket)
    out(f"Propose {shown} to A -> APPROVE, total {a['total']}, approval "
        f"{a['approval_id'][:8]}... (held, never used)")
    out(f"Propose {shown} to B -> REJECT by {b['rule_id']}: {b['reason']}")
    out("        That is SELLABLE's policy gateway refusing the agent's proposal, "
        "not a merchant refusing to sell.")

    # 5. nothing was paid; only A holds a pending approval
    st = "money"
    orders = srv.tool(st, "list_orders")["orders"]
    _check(orders == [] and cli(st, "orders") == [], st, f"orders exist: {orders}")
    after = {k: cli(st, "mission", "inspect", mid) for k, mid in mids.items()}
    _check(after["A"]["spent_paise"] == 0 and after["A"]["committed_paise"] == total
           and len(after["A"]["approval_ids"]) == 1 and not after["A"]["order_ids"], st,
           f"mission A state after approval is wrong: {after['A']}")
    _check(after["B"]["spent_paise"] == 0 and after["B"]["committed_paise"] == 0
           and not after["B"]["approval_ids"] and not after["B"]["order_ids"], st,
           f"mission B state after rejection is wrong: {after['B']}")
    out(f"Money   place_order never called; 0 orders. A: {_inr(0)} spent, {_inr(total)} held "
        f"by the unused approval. B: {_inr(0)} spent, nothing held.")

    # 6. the audit chain, checked by a separate process
    st = "audit"
    chain = cli(st, "audit", "verify", ok_codes=(0, 2))
    _check(chain.get("ok") is True, st, f"audit chain does not verify: {chain}")
    rows = cli(st, "audit", "log", "--limit", "0")
    for k, want in (("A", "APPROVE"), ("B", EXPECTED_REJECT)):
        mine = [r for r in rows if r["mission_id"] == mids[k]]
        got = [(r["type"], r["status"]) for r in mine]
        _check(got == [("MISSION_SIGNED", None), ("PROPOSAL", want)], st,
               f"audit rows for mission {k}: {got}")
    _check(not any(r["type"] == "ORDER" for r in rows), st, "audit log records an order")
    out(f"Audit   hash chain verified over {chain['entries']} entries; mission A: PROPOSAL "
        f"APPROVE, mission B: PROPOSAL {EXPECTED_REJECT}, no ORDER")

    result = {"sku": product["sku"], "price_paise": price, "A": a["decision"],
              "B": f"{b['decision']}:{b['rule_id']}", "orders": 0, "audit": "ok"}
    out("RESULT " + " ".join(f"{k}={v}" for k, v in result.items()))
    return result


def main(timeout: float = 20.0) -> int:
    try:
        run(timeout=timeout)
    except DemoError as e:
        print(f"FAIL at stage '{e.stage}': {e}", file=sys.stderr)
        return 1
    print("PASS: one proposal approved and one rejected by the stated rule; nothing paid; "
          "audit verified.")
    return 0
