"""--confirm-over: the person is asked through MCP elicitation before a large basket is placed."""
from __future__ import annotations

import json
import time

import pytest

from mcp_server import server
from tests.mcp.test_mcp_server import Client, _edit_mission, cli

SKU = "XKIDS-001"
FORM = {"elicitation": {}}


def _price() -> int:
    return server.CATALOG[SKU]["price_paise"]


def _mission(home, over: int | None) -> str:
    option = [] if over is None else ["--confirm-over", f"{over // 100}.{over % 100:02d}"]
    r = cli(home, "mission", "new", "--budget", "2000", "--category", "books", *option)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["mission_id"]


class Person(Client):
    """A scripted client: sends place_order, then plays the user's side of the question."""

    def __init__(self, home, capabilities=FORM):
        super().__init__(home)
        self.call("initialize", {"protocolVersion": "2025-06-18", "capabilities": capabilities,
                                 "clientInfo": {"name": "pytest", "version": "0"}})

    def send(self, **msg) -> None:
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
        self.p.stdin.flush()

    def read(self) -> dict:
        return json.loads(self.p.stdout.readline())

    def approve(self, mid: str, qty: int = 1) -> str:
        r = self.tool("propose_purchase", mission_id=mid, items=[{"sku": SKU, "qty": qty}])
        assert r["decision"] == "APPROVE", r
        return r["approval_id"]

    def place(self, approval_id: str, call_id="order", **extra) -> dict:
        """Send place_order and return the next message, which may be the question."""
        self.send(id=call_id, method="tools/call", params={
            "name": "place_order", "arguments": {"approval_id": approval_id, **extra}})
        return self.read()

    def ask(self, approval_id: str) -> dict:
        question = self.place(approval_id)
        assert question["method"] == "elicitation/create", question
        return question

    def outcome(self) -> dict:
        reply = self.read()
        assert reply["id"] == "order", reply
        return reply["result"]["structuredContent"]

    def orders(self) -> list:
        return self.tool("list_orders")["orders"]


@pytest.fixture
def person(tmp_path):
    p = Person(tmp_path)
    yield p, tmp_path
    p.close()


def _assert_unused(p: Person, home, approval_id: str, mid: str) -> None:
    assert p.orders() == []
    assert json.loads((home / "approvals.json").read_text(encoding="utf-8"))[approval_id]["used"] is False
    listed = {m["mission_id"]: m for m in p.tool("list_missions")["missions"]}
    assert listed[mid]["remaining_paise"] == 200_000 - _price()  # only the approval's own hold


def test_accept_places_the_order_the_person_was_shown(person):
    p, home = person
    mid = _mission(home, _price())  # at the threshold counts
    question = p.ask(p.approve(mid))
    params = question["params"]
    assert params["requestedSchema"] == {"type": "object", "properties": {}}
    for part in (server.CATALOG[SKU]["name"], SKU, server._inr(_price()), mid):
        assert part in params["message"]
    p.send(id=question["id"], result={"action": "accept", "content": {}})
    order = p.outcome()
    assert order["status"] == "PAID" and order["amount_paise"] == _price()
    assert len(p.orders()) == 1


@pytest.mark.parametrize("answer", [
    {"result": {"action": "decline"}}, {"result": {"action": "cancel"}},
    {"result": {"action": "ACCEPT"}}, {"result": {"action": ["accept"]}}, {"result": {}},
    {"result": "accept"}, {"error": {"code": -32601, "message": "no"}},
])
def test_anything_but_accept_places_nothing(person, answer):
    p, home = person
    mid = _mission(home, 100)
    approval = p.approve(mid)
    p.send(id=p.ask(approval)["id"], **answer)
    refused = p.outcome()
    assert refused["status"] == "REFUSED" and refused["rule_id"] == "CONFIRM_REFUSED"
    _assert_unused(p, home, approval, mid)
    # The approval was not spent, so the person can still accept it.
    p.send(id=p.ask(approval)["id"], result={"action": "accept"})
    assert p.outcome()["status"] == "PAID"


@pytest.mark.parametrize("capabilities", [
    {}, {"elicitation": {"url": {}}}, {"elicitation": None}, {"elicitation": True}, None,
])
def test_client_without_form_elicitation_is_refused(tmp_path, capabilities):
    p = Person(tmp_path, capabilities)
    try:
        mid = _mission(tmp_path, 100)
        approval = p.approve(mid)
        reply = p.place(approval)
        refused = reply["result"]["structuredContent"]
        assert refused["status"] == "REFUSED" and refused["rule_id"] == "CONFIRM_UNAVAILABLE"
        _assert_unused(p, tmp_path, approval, mid)
    finally:
        p.close()


def test_client_with_form_and_url_elicitation_is_asked(tmp_path):
    p = Person(tmp_path, {"elicitation": {"form": {}, "url": {}}})
    try:
        p.send(id=p.ask(p.approve(_mission(tmp_path, 100)))["id"], result={"action": "accept"})
        assert p.outcome()["status"] == "PAID"
    finally:
        p.close()


def test_a_transport_that_cannot_ask_is_refused(tmp_path, monkeypatch):
    """HTTP and merchant mode call handle_message without a way to ask."""
    monkeypatch.setenv("SELLABLE_HOME", str(tmp_path))
    mid = _mission(tmp_path, 100)
    server.handle_message({"id": 1, "method": "initialize", "params": {"capabilities": FORM}})
    approval = server.tool_propose_purchase(mid, [{"sku": SKU, "qty": 1}])["approval_id"]
    reply = json.loads(server.handle_message({"id": 2, "method": "tools/call", "params": {
        "name": "place_order", "arguments": {"approval_id": approval}}}))
    assert reply["result"]["structuredContent"]["rule_id"] == "CONFIRM_UNAVAILABLE"
    assert server.store.orders() == {}


@pytest.mark.parametrize("over", [None, "just above"])
def test_no_question_without_a_threshold_or_below_it(person, over):
    p, home = person
    reply = p.place(p.approve(_mission(home, over and _price() + 1)))
    assert reply["result"]["structuredContent"]["status"] == "PAID"


@pytest.mark.parametrize("name", ["confirmed", "action", "confirmation"])
def test_the_agent_cannot_answer_for_the_person(person, name):
    p, home = person
    reply = p.place(p.approve(_mission(home, 100)), **{name: "accept"})
    result = reply["result"]
    assert result["isError"] is True
    assert name in result["content"][0]["text"]
    assert p.orders() == []


@pytest.mark.parametrize("value", [10_000_000, "REMOVE", None, "abc"])
def test_a_tampered_threshold_fails_the_signature(person, value):
    p, home = person
    mid = _mission(home, 100)
    held = p.approve(mid)
    _edit_mission(home, mid, confirm_over_paise=value)
    late = p.place(held)["result"]["structuredContent"]
    assert late["status"] == "REFUSED" and "R9_SIGNATURE" in late["reason"]
    r = p.tool("propose_purchase", mission_id=mid, items=[{"sku": SKU, "qty": 1}])
    assert r["decision"] == "REJECT" and r["rule_id"] == "R9_SIGNATURE"
    assert p.orders() == []


def _edit_approval(home, approval_id: str, **changes) -> None:
    f = home / "approvals.json"
    approvals = json.loads(f.read_text(encoding="utf-8"))
    approvals[approval_id].update(changes)
    f.write_text(json.dumps(approvals), encoding="utf-8")


@pytest.mark.parametrize("changes, reason", [
    ({"expires_at": 0}, "expired"),
    ({"used": True}, "already used"),
    ({"items": [[SKU, 2]]}, "amount changed"),
    ({"items": [[SKU, 2]], "amount_paise": 2 * _price()}, "not the one the user accepted"),
])
def test_an_approval_that_changed_while_waiting_is_refused(person, changes, reason):
    p, home = person
    approval = p.approve(_mission(home, 100))
    question = p.ask(approval)
    _edit_approval(home, approval, **changes)
    p.send(id=question["id"], result={"action": "accept"})
    refused = p.outcome()
    assert refused["status"] == "REFUSED" and reason in refused["reason"]
    assert p.orders() == []


@pytest.mark.parametrize("action, rule_id", [
    ("decline", "CONFIRM_REFUSED"), ("cancel", "CONFIRM_REFUSED"), ("accept", "CONFIRM_CHANGED"),
])
def test_a_basket_that_shrank_below_the_threshold_still_needs_the_answer(person, action, rule_id):
    p, home = person
    approval = p.approve(_mission(home, 2 * _price()), qty=2)
    question = p.ask(approval)
    _edit_approval(home, approval, items=[[SKU, 1]], amount_paise=_price())
    p.send(id=question["id"], result={"action": action})
    assert p.outcome()["rule_id"] == rule_id
    assert p.orders() == []


def test_the_store_is_free_while_the_person_decides(person):
    p, home = person
    question = p.ask(p.approve(_mission(home, 100)))
    other = Client(home)
    try:
        start = time.monotonic()
        plain = other.tool("propose_purchase", mission_id=_mission(home, None),
                           items=[{"sku": SKU, "qty": 1}])
        assert other.tool("place_order", approval_id=plain["approval_id"])["status"] == "PAID"
        assert time.monotonic() - start < 20  # the lock would time out at 30 s
    finally:
        other.close()
    p.send(id=question["id"], result={"action": "accept"})
    assert p.outcome()["status"] == "PAID"


def test_while_waiting_pings_are_answered_and_other_requests_wait_in_order(person):
    p, home = person
    question = p.ask(p.approve(_mission(home, 100)))
    p.send(id="list", method="tools/list")
    p.send(method="notifications/progress")
    p.send(id="someone else", result={"action": "accept"})
    p.send(id="ping", method="ping")
    assert p.read() == {"jsonrpc": "2.0", "id": "ping", "result": {}}
    p.send(id=question["id"], result={"action": "decline"})
    assert p.outcome()["rule_id"] == "CONFIRM_REFUSED"
    assert p.read()["id"] == "list"
    # A second reply to a closed question is ignored, not answered or believed.
    p.send(id=question["id"], result={"action": "accept"})
    assert p.call("ping")["id"] == p.n
    assert p.orders() == []


def test_the_queue_of_waiting_requests_is_limited(person):
    p, home = person
    question = p.ask(p.approve(_mission(home, 100)))
    for i in range(server.MAX_WAITING + 1):
        p.send(id=i, method="tools/list")
    busy = p.read()
    assert busy["id"] == server.MAX_WAITING and "busy" in busy["error"]["message"]
    p.send(id=question["id"], result={"action": "accept"})
    assert p.outcome()["status"] == "PAID"
    assert [p.read()["id"] for _ in range(server.MAX_WAITING)] == list(range(server.MAX_WAITING))


def test_cancelling_the_call_withdraws_the_question(person):
    p, home = person
    mid = _mission(home, 100)
    approval = p.approve(mid)
    question = p.ask(approval)
    p.send(method="notifications/cancelled", params={"requestId": "order"})
    withdrawn = p.read()
    assert withdrawn["method"] == "notifications/cancelled"
    assert withdrawn["params"]["requestId"] == question["id"]
    assert p.outcome()["rule_id"] == "CONFIRM_REFUSED"
    _assert_unused(p, home, approval, mid)


def test_a_waiting_order_that_is_cancelled_never_runs(person):
    p, home = person
    small = p.approve(_mission(home, None))
    question = p.ask(p.approve(_mission(home, 100)))
    p.send(id="small", method="tools/call",
           params={"name": "place_order", "arguments": {"approval_id": small}})
    p.send(method="notifications/cancelled", params={"requestId": "small"})
    p.send(id=question["id"], result={"action": "decline"})
    assert p.outcome()["status"] == "REFUSED"
    assert p.orders() == []


def test_a_client_that_disconnects_places_nothing(tmp_path):
    p = Person(tmp_path)
    p.ask(p.approve(_mission(tmp_path, 100)))
    p.close()
    assert p.p.returncode == 0
    assert not (tmp_path / "orders.json").exists()


def test_threshold_is_stored_shown_and_audited_only_when_set(person):
    p, home = person
    asked, plain = _mission(home, 100_000), _mission(home, None)
    ms = json.loads((home / "missions.json").read_text(encoding="utf-8"))
    log = (home / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    signed = {b["mission_id"]: b for b in (json.loads(line)["body"] for line in log)}
    for saved in (ms, signed):
        assert saved[asked]["confirm_over_paise"] == 100_000
        assert "confirm_over_paise" not in saved[plain]
    listed = {m["mission_id"]: m for m in p.tool("list_missions")["missions"]}
    assert listed[asked]["confirm_over"] == "₹1,000.00"
    assert "confirm_over" not in listed[plain]


@pytest.mark.parametrize("value, message", [
    ("0", "--confirm-over must be a positive number of rupees"),
    ("abc", "--confirm-over must be an amount in rupees"),
])
def test_cli_refuses_a_bad_threshold(tmp_path, value, message):
    r = cli(tmp_path, "mission", "new", "--budget", "2000", "--category", "books",
            "--confirm-over", value)
    assert r.returncode == 2 and message in r.stderr
    assert not (tmp_path / "missions.json").exists()


def test_confirm_over_gte_budget_warns_on_stderr(tmp_path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    r = cli(home, "mission", "new", "--budget", "2000", "--category", "books", "--confirm-over", "5000")
    assert r.returncode == 0
    assert json.loads(r.stdout)["confirm_over_paise"] == 500000
    assert "Warning:" in r.stderr and "confirm-over" in r.stderr


def test_normal_mission_has_no_limit_warning(tmp_path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    r = cli(home, "mission", "new", "--budget", "2000", "--category", "books", "--confirm-over", "500")
    assert r.returncode == 0
    assert "Warning:" not in r.stderr


def test_confirm_over_equal_to_budget_does_not_warn(tmp_path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    r = cli(home, "mission", "new", "--budget", "2000", "--category", "books", "--confirm-over", "2000")
    assert r.returncode == 0
    assert "Warning:" not in r.stderr
