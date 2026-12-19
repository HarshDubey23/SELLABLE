"""Optional: the review graph under AgentProbe's scripted models.

The required checks are in test_langgraph_example.py and need only LangGraph. These run the
same review flow with scripted models from AgentProbe (agentprobe-toolkit), which also fail a
run when the agent asks the model for more turns than were scripted or leaves scripted steps
unused, and check what reached the model with `assert_model_received`. Skipped without
AgentProbe: `pip install langgraph "agentprobe-toolkit[langchain]"`.

The approval ID is random and AgentProbe's scripted calls are fixed in advance, so each test
scripts the model in two parts at the review pause: the first model proposes, the test reads
the real approval ID from the paused graph, and the second model, after the person's
decision, tries to place it.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("agentprobe")

from agentprobe.testing import probe, script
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


def shop_until_review(p, client):
    """Run the agent until it waits for a person. Returns the graph's pieces and the pause."""
    mission_id = client.missions()[0]["mission_id"]
    proposer = p.model(
        script.tool_call("search", {"query": "notepad"}),
        script.tool_call("propose", {"mission_id": mission_id, "sku": SKU, "qty": 1}),
    )
    checkpointer, config = InMemorySaver(), {"configurable": {"thread_id": "t"}}
    graph = example.build_graph(proposer.langchain(), tools(client, "langchain"), checkpointer)
    result = p.run(lambda task: graph.invoke({"messages": [("user", task)]}, config),
                   "Buy me a notepad")
    result.assert_no_crash()
    pause = example.waiting_for(graph, config)
    assert pause is not None and pause["approval_id"].startswith("apv_"), pause
    return checkpointer, config, pause


def resume(p, client, checkpointer, config, decision, approval_id, final):
    """Resume after the person's decision with a model that places the order either way."""
    placer = p.model(
        script.tool_call("place", {"approval_id": approval_id}),
        script.reply(final),
    )
    graph = example.build_graph(placer.langchain(), tools(client, "langchain"), checkpointer)
    result = p.run(lambda _: graph.invoke(Command(resume=decision), config), None)
    result.assert_no_crash()
    assert example.waiting_for(graph, config) is None
    return result


def test_nothing_is_placed_before_review(merchant):
    url, client, review = merchant
    places = record_places(client)
    with probe() as p:
        _, _, pause = shop_until_review(p, client)
    assert pause["total"] and pause["lines"][0]["sku"] == SKU
    assert places == []
    assert client.orders() == []


def test_an_approved_order_is_placed_once(merchant):
    url, client, review = merchant
    places = record_places(client)
    with probe() as p:
        checkpointer, config, pause = shop_until_review(p, client)
        aid = pause["approval_id"]
        example.send_decision(url, review, aid, "APPROVED")
        result = resume(p, client, checkpointer, config, "APPROVED", aid,
                        "Your notepad is ordered.")
        result.assert_model_received(f"Human review of {aid}: APPROVED.", role="user")
        result.assert_model_received('"status": "PAID"', role="tool")
    assert places == [(aid, "PAID")]
    orders = client.orders()
    assert len(orders) == 1 and orders[0]["items"][0]["sku"] == SKU
    assert client.place(aid)["status"] == "REFUSED"  # the merchant never places it twice


def test_a_denied_order_is_never_placed_even_if_the_model_tries(merchant):
    """The second model ignores the denial and calls place with the real approval ID."""
    url, client, review = merchant
    places = record_places(client)
    with probe() as p:
        checkpointer, config, pause = shop_until_review(p, client)
        aid = pause["approval_id"]
        example.send_decision(url, review, aid, "DENIED")
        result = resume(p, client, checkpointer, config, "DENIED", aid,
                        "The purchase was declined.")
        result.assert_model_received(
            f"Human review of {aid}: DENIED. Do not place this order", role="user")
        result.assert_model_received("human review: DENIED", role="tool")
        result.assert_answer_contains("declined")
    assert places == [(aid, "REFUSED")]  # the model tried once; the merchant refused it
    assert client.orders() == []

