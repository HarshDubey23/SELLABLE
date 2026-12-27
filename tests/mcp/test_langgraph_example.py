"""examples/langgraph_agent.py pauses on PENDING and lets the merchant decide.

Runs offline: a real merchant (`sellable-merchant csv examples/shop.csv`, started by the
example's `local_merchant`) in a subprocess, and the example's own scripted model instead of
an LLM. Needs only LangGraph (`pip install -r sdk/frameworks.txt`); skipped without it.
test_langgraph_agentprobe.py runs the review flow again under AgentProbe, when installed.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("langgraph")

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from mcp_server.client import Client
from mcp_server.frameworks import tools

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "langgraph_agent", ROOT / "examples" / "langgraph_agent.py")
example = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(example)

SKU = example.OFFLINE_SKU
call = example.call


@pytest.fixture
def merchant(tmp_path):
    """A merchant for examples/shop.csv, with human review, on a free port."""
    with example.local_merchant(str(tmp_path)) as (url, agent, review):
        yield url, Client(agent, url + "/mcp"), review


def record_places(client) -> list[tuple[str, str]]:
    """Every `place` the agent's tools send to the merchant, as (approval_id, status).

    Recorded at the client, under the tool, so an extra call is counted even though the
    merchant refuses it."""
    sent: list[tuple[str, str]] = []
    place = client.place

    def recording(approval_id: str):
        result = place(approval_id)
        sent.append((approval_id, result["status"]))
        return result

    client.place = recording
    return sent


def placing(messages):
    """The model's step after the decision: place the proposed order, whatever was decided."""
    return call("place", approval_id=example.tool_result(messages, "propose")["approval_id"])


def shop_until_review(client, *after_review):
    """Run the agent until it waits for a person. Returns the model, graph, config and pause."""
    mission_id = client.missions()[0]["mission_id"]
    model = example.scripted_model(
        call("search", query="notebook"),
        call("propose", mission_id=mission_id, sku=SKU, qty=1),
        *after_review,
    )
    graph = example.build_graph(model, tools(client, "langchain"), InMemorySaver())
    config = {"configurable": {"thread_id": "t"}}
    graph.invoke({"messages": [("user", "Buy me a notebook")]}, config)
    pause = example.waiting_for(graph, config)
    assert pause is not None and pause["approval_id"].startswith("apv_"), pause
    return model, graph, config, pause


def contents(result, kind):
    return [str(m.content) for m in result["messages"] if getattr(m, "type", None) == kind]


def test_nothing_is_placed_before_review_and_the_pause_shows_the_proposal(merchant):
    url, client, review = merchant
    places = record_places(client)
    _, _, _, pause = shop_until_review(client, placing, "done")
    assert pause["total"] == "₹275.00"
    assert [(line["sku"], line["qty"]) for line in pause["lines"]] == [(SKU, 1)]
    assert example.describe(pause) == f"{pause['approval_id']}: 1 x {SKU} at ₹275.00; total ₹275.00"
    assert example.recorded_decision(url, review, pause["approval_id"]) == "PENDING"
    assert places == []
    assert client.orders() == []


def test_an_approved_order_is_placed_once(merchant):
    url, client, review = merchant
    places = record_places(client)
    model, graph, config, pause = shop_until_review(client, placing, "Your notebook is ordered.")
    aid = pause["approval_id"]
    example.send_decision(url, review, aid, "APPROVED")
    result = graph.invoke(Command(resume="APPROVED"), config)
    assert example.waiting_for(graph, config) is None and model.unused == 0
    assert f"Human review of {aid}: APPROVED." in contents(result, "human")
    assert example.tool_result(result["messages"], "place")["status"] == "PAID"
    assert places == [(aid, "PAID")]
    orders = client.orders()
    assert len(orders) == 1 and orders[0]["items"][0]["sku"] == SKU
    assert client.place(aid)["status"] == "REFUSED"  # the merchant never places it twice


def test_a_denied_order_is_never_placed_even_if_the_model_tries(merchant):
    """After the denial the model calls place with the real approval ID anyway."""
    url, client, review = merchant
    places = record_places(client)
    model, graph, config, pause = shop_until_review(client, placing, "The purchase was declined.")
    aid = pause["approval_id"]
    example.send_decision(url, review, aid, "DENIED")
    result = graph.invoke(Command(resume="DENIED"), config)
    assert example.waiting_for(graph, config) is None and model.unused == 0
    assert (f"Human review of {aid}: DENIED. Do not place this order; tell the user it was declined."
            in contents(result, "human"))
    assert example.tool_result(result["messages"], "place") == {
        "status": "REFUSED", "reason": "human review: DENIED"}
    assert places == [(aid, "REFUSED")]  # the model tried once; the merchant refused it
    assert client.orders() == []


def test_two_pending_proposals_are_not_reviewed_or_placed(merchant):
    """One proposal waits for review at a time; two at once get no pause and no order."""
    from langchain_core.messages import AIMessage

    url, client, review = merchant
    places = record_places(client)
    mission_id = client.missions()[0]["mission_id"]
    both = AIMessage(content="", tool_calls=[
        {"name": "propose", "args": {"mission_id": mission_id, "sku": SKU, "qty": qty},
         "id": f"two_{qty}", "type": "tool_call"} for qty in (1, 2)])
    model = example.scripted_model(both, "I'll propose one basket at a time.")
    graph = example.build_graph(model, tools(client, "langchain"), InMemorySaver())
    config = {"configurable": {"thread_id": "t"}}
    result = graph.invoke({"messages": [("user", "Buy two notebooks")]}, config)
    assert example.waiting_for(graph, config) is None and model.unused == 0
    ids = [example.json.loads(m.content)["approval_id"] for m in result["messages"]
           if getattr(m, "type", None) == "tool"]
    assert len(ids) == 2 and all(example.recorded_decision(url, review, aid) == "PENDING" for aid in ids)
    assert (f"Only one proposal can wait for review at a time, so none of these was sent for "
            f"review: {', '.join(ids)}." in contents(result, "human")[-1])
    assert places == [] and client.orders() == []


def test_the_live_wait_trusts_the_merchant_not_the_keyboard(merchant):
    """`--live` resumes with what the merchant recorded, and keeps waiting while it is PENDING."""
    url, client, review = merchant
    _, _, _, pause = shop_until_review(client, placing, "done")
    aid = pause["approval_id"]
    waits = []

    def person_presses_enter():
        waits.append(1)
        if len(waits) == 2:  # the person decides in the dashboard before the second Enter
            example.send_decision(url, review, aid, "DENIED")

    read = lambda: example.recorded_decision(url, review, aid)  # noqa: E731
    assert example.wait_for_decision(read, person_presses_enter) == "DENIED"
    assert len(waits) == 2


@pytest.mark.parametrize("state", ["EXPIRED", "ORDERED"])
def test_the_wait_stops_for_a_proposal_that_cannot_be_decided(state):
    with pytest.raises(RuntimeError, match=f"the proposal is {state}"):
        example.wait_for_decision(lambda: state, lambda: None)


def test_the_scripted_model_fails_on_a_turn_it_was_not_given():
    model = example.scripted_model("only reply")
    model.invoke("hi")
    with pytest.raises(AssertionError, match="asked for turn 2; only 1 were scripted"):
        model.invoke("again")


def test_the_offline_run_places_an_approved_order():
    lines: list[str] = []
    orders = example.run_offline(lambda: "APPROVED", lines.append)
    assert len(orders) == 1 and orders[0]["items"][0]["sku"] == SKU
    assert lines[0].startswith("Waiting for review of apv_") and f"1 x {SKU}" in lines[0]
    assert "The merchant recorded APPROVED. The scripted model now calls place either way." in lines
    places = [line for line in lines if line.startswith("place: ")]
    assert len(places) == 1 and '"status": "PAID"' in places[0], lines
    assert "Orders at the merchant: 1" in lines


def test_the_offline_default_needs_no_key_and_the_merchant_refuses_a_denial(capsys, monkeypatch):
    for key in ("OPENAI_API_KEY", "MERCHANT_URL", "SELLABLE_AGENT_TOKEN", "SELLABLE_REVIEW_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    assert example.main(["--decide", "denied"]) == 0
    out = capsys.readouterr().out
    assert "The merchant recorded DENIED" in out
    assert 'place: {"status": "REFUSED", "reason": "human review: DENIED"}' in out
    assert "Orders at the merchant: 0" in out


def test_live_mode_needs_the_review_token(capsys, monkeypatch):
    monkeypatch.setenv("MERCHANT_URL", "http://127.0.0.1:1/mcp")
    monkeypatch.setenv("SELLABLE_AGENT_TOKEN", "a" * 64)
    monkeypatch.delenv("SELLABLE_REVIEW_TOKEN", raising=False)
    assert example.main(["--live", "Buy me a notebook"]) == 2
    assert "SELLABLE_REVIEW_TOKEN" in capsys.readouterr().err
