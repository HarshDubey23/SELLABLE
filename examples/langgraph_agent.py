"""Use SELLABLE from a LangGraph agent that pauses for human review.

The agent shops through `mcp_server.frameworks.tools(client, "langchain")`, the
same five tools the other framework examples use. When `propose` comes back
PENDING, the graph stops with LangGraph's `interrupt()` and shows the person
that one proposal: its approval ID, items and total. It resumes with the
decision the merchant recorded, and only then may the agent call `place`. The
merchant refuses `place` for anything a person has not approved, whatever the
model does. One proposal waits for review at a time: if a step leaves more than
one PENDING, the graph pauses for none of them and tells the model so.

Offline (the default, no model key): the example starts its own merchant for
examples/shop.csv and drives the graph with a small scripted model. At the
pause you type the decision, the example sends it to the merchant's `/decide`
endpoint (the request the dashboard sends) and resumes with the decision the
merchant then reports. The scripted model calls `place` whatever you decided,
so a denial shows the merchant refusing it:

    pip install langgraph
    python examples/langgraph_agent.py
    python examples/langgraph_agent.py --decide DENIED      # no prompt

With a real model (`--live`), against a merchant you started. Start it with two
different tokens of 32+ characters (it prints the dashboard URL):

    export SELLABLE_AGENT_TOKEN=$(python -c "import secrets; print(secrets.token_hex(32))")
    export SELLABLE_REVIEW_TOKEN=$(python -c "import secrets; print(secrets.token_hex(32))")
    sellable-merchant csv examples/shop.csv --data /tmp/sellable-shop --budget 1000 --allow office

Then, in another shell with the same two tokens:

    pip install langgraph "langchain[openai]"
    export MERCHANT_URL=http://127.0.0.1:8795/mcp
    export OPENAI_API_KEY=...                     # the provider's key
    export MODEL=openai:gpt-4o-mini               # optional
    python examples/langgraph_agent.py --live "Buy me a notebook"

The run stops at the review step and shows the proposal. Decide it in the
dashboard and press Enter: the example reads the decision back from the
merchant (with SELLABLE_REVIEW_TOKEN) and keeps waiting until one is recorded,
so nothing you type stands in for the dashboard.
"""
import itertools
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

INSTALL_HINT = (
    "LangGraph is optional and is not installed. Install it with:\n"
    "  pip install langgraph                         # offline run\n"
    '  pip install langgraph "langchain[openai]"     # --live'
)
DECISIONS = ("APPROVED", "DENIED")
OFFLINE_SKU = "PAD-21"  # a grid notebook in examples/shop.csv, inside the offline mission's budget
INSTRUCTIONS = (
    "Shop inside a signed mission. Call missions, search the catalog, then propose one basket "
    "with a sku and qty. A PENDING proposal waits for a person; after their decision, call place "
    "with the approval_id only if they approved it. You cannot set prices, payees or budgets."
)


def load_framework() -> Any | None:
    """Import LangGraph, or None when it is absent."""
    try:
        import langgraph  # noqa: F401
    except ImportError:
        return None
    return True


# A scripted chat model, so the example and its tests run without a model key.

_call_ids = itertools.count(1)


def call(name: str, **args: Any) -> Any:
    """One tool call from the model."""
    from langchain_core.messages import AIMessage

    return AIMessage(content="", tool_calls=[
        {"name": name, "args": args, "id": f"call_{next(_call_ids)}", "type": "tool_call"}])


def scripted_model(*steps: Any) -> Any:
    """A chat model that returns `steps` in order, one per turn.

    A step is a message, a string (a text reply) or a function of the messages so far that
    returns one (so a step can read an approval ID from an earlier tool result). Asking for a
    turn past the end raises, and `unused` counts steps that were never reached."""
    from langchain_core.language_models.chat_models import BaseChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    class Scripted(BaseChatModel):
        script: list[Any]
        turns: int = 0

        @property
        def _llm_type(self) -> str:
            return "scripted"

        @property
        def unused(self) -> int:
            return len(self.script) - self.turns

        def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
            return self

        def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None,
                      **kwargs: Any) -> ChatResult:
            if self.turns >= len(self.script):
                raise AssertionError(
                    f"the agent asked for turn {self.turns + 1}; only {len(self.script)} were scripted")
            step = self.script[self.turns]
            self.turns += 1
            message = step(messages) if callable(step) else step
            if isinstance(message, str):
                message = AIMessage(content=message)
            return ChatResult(generations=[ChatGeneration(message=message)])

    return Scripted(script=list(steps))


def tool_result(messages: list[Any], name: str) -> dict[str, Any]:
    """The latest result of tool `name`, decoded."""
    for message in reversed(messages):
        if getattr(message, "type", None) == "tool" and message.name == name:
            return json.loads(message.content)
    raise LookupError(f"no {name} result yet")


# The graph.

def pending_reviews(messages: list[Any]) -> list[dict[str, Any]]:
    """The PENDING verdicts from the latest batch of tool results."""
    pending = []
    for message in reversed(messages):
        if getattr(message, "type", None) != "tool":
            break
        if message.name != "propose":
            continue
        try:
            verdict = json.loads(message.content)
        except (TypeError, ValueError):
            continue
        if isinstance(verdict, dict) and verdict.get("decision") == "PENDING":
            pending.append(verdict)
    return pending[::-1]


def build_graph(model: Any, tools: list[Any], checkpointer: Any) -> Any:
    """agent -> tools -> (review if PENDING) -> agent, until the model answers in text."""
    from langchain_core.messages import HumanMessage, SystemMessage
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode, tools_condition
    from langgraph.types import interrupt

    bound = model.bind_tools(tools)

    def agent(state: MessagesState) -> dict[str, Any]:
        return {"messages": [bound.invoke([SystemMessage(INSTRUCTIONS), *state["messages"]])]}

    def after_tools(state: MessagesState) -> str:
        return "review" if pending_reviews(state["messages"]) else "agent"

    def review(state: MessagesState) -> dict[str, Any]:
        pending = pending_reviews(state["messages"])
        if len(pending) > 1:
            ids = ", ".join(v["approval_id"] for v in pending)
            return {"messages": [HumanMessage(
                f"Only one proposal can wait for review at a time, so none of these was sent for "
                f"review: {ids}. Do not place them; propose one basket and wait for its decision.")]}
        verdict = pending[0]
        decision = interrupt({"approval_id": verdict["approval_id"], "total": verdict.get("total"),
                              "lines": verdict.get("lines")})
        if decision not in DECISIONS:
            raise ValueError(f"resume with one of {DECISIONS}, not {decision!r}")
        note = f"Human review of {verdict['approval_id']}: {decision}."
        if decision == "DENIED":
            note += " Do not place this order; tell the user it was declined."
        return {"messages": [HumanMessage(note)]}

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent)
    graph.add_node("tools", ToolNode(tools))
    graph.add_node("review", review)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    graph.add_conditional_edges("tools", after_tools, {"review": "review", "agent": "agent"})
    graph.add_edge("review", "agent")
    return graph.compile(checkpointer=checkpointer)


def waiting_for(graph: Any, config: dict[str, Any]) -> dict[str, Any] | None:
    """The review the graph is paused on, or None when it finished."""
    for task in graph.get_state(config).tasks:
        for pause in task.interrupts:
            return pause.value
    return None


def describe(pause: dict[str, Any]) -> str:
    """The proposal a person is deciding: its approval ID, items and total."""
    items = ", ".join(f"{line['qty']} x {line['sku']} at {line['unit']}" for line in pause["lines"] or [])
    return f"{pause['approval_id']}: {items}; total {pause['total']}"


def answer(result: dict[str, Any]) -> str:
    content = result["messages"][-1].content
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content)


# The merchant's side of the review.

def _post(url: str, token: str, body: dict[str, Any]) -> Any:
    req = Request(url, json.dumps(body).encode(), {"Content-Type": "application/json",
                                                   "Authorization": "Bearer " + token})
    with urlopen(req, timeout=10) as response:
        return json.load(response)


def send_decision(url: str, review_token: str, approval_id: str, decision: str) -> None:
    """The request the dashboard sends when a person decides."""
    _post(url + "/decide", review_token, {"id": approval_id, "decision": decision})


def recorded_decision(url: str, review_token: str, approval_id: str) -> str:
    """The review state the merchant holds for `approval_id` (PENDING, APPROVED, DENIED, ...)."""
    for row in _post(url + "/reviews", review_token, {})["reviews"]:
        if row["id"] == approval_id:
            return str(row["state"])
    raise LookupError(f"the merchant has no review {approval_id}")


def wait_for_decision(read: Callable[[], str], wait: Callable[[], None]) -> str:
    """The merchant's recorded decision, calling `wait` while it is still PENDING."""
    while True:
        state = read()
        if state in DECISIONS:
            return state
        if state != "PENDING":
            raise RuntimeError(f"the proposal is {state}, not waiting for review; propose again")
        wait()


def ask_decision() -> str:
    decision = ""
    while decision not in DECISIONS:
        decision = input(f"{'/'.join(DECISIONS)}: ").strip().upper()
    return decision


@contextmanager
def local_merchant(data_dir: str) -> Iterator[tuple[str, str, str]]:
    """A merchant for examples/shop.csv on a free port: (url, agent token, review token)."""
    agent, review = secrets.token_hex(32), secrets.token_hex(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "mcp_server.merchant", "csv", str(REPO / "examples" / "shop.csv"),
         "--port", str(port), "--data", data_dir, "--budget", "1000", "--allow", "office"],
        cwd=REPO, env=dict(os.environ, SELLABLE_AGENT_TOKEN=agent, SELLABLE_REVIEW_TOKEN=review),
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(300):
            if proc.poll() is not None:
                raise RuntimeError("merchant exited: " + proc.stderr.read().decode())
            try:
                with urlopen(url, timeout=2):
                    break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("merchant did not start")
        yield url, agent, review
    finally:
        proc.terminate()
        proc.wait(timeout=15)


# The two ways to run it.

def run_offline(decide: Callable[[], str] = ask_decision,
                out: Callable[[str], None] = print) -> list[dict[str, Any]]:
    """Shop with a scripted model against a local merchant; returns the merchant's orders."""
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    from mcp_server.client import Client
    from mcp_server.frameworks import tools

    with tempfile.TemporaryDirectory() as data, local_merchant(data) as (url, agent, review):
        client = Client(agent, url + "/mcp")
        mission_id = client.missions()[0]["mission_id"]
        model = scripted_model(
            call("search", query="notebook"),
            call("propose", mission_id=mission_id, sku=OFFLINE_SKU, qty=1),
            # After the decision, place the order whatever it was.
            lambda messages: call("place", approval_id=tool_result(messages, "propose")["approval_id"]),
            "That's the merchant's answer to the order above.",
        )
        graph = build_graph(model, tools(client, "langchain"), InMemorySaver())
        config = {"configurable": {"thread_id": "offline"}}
        graph.invoke({"messages": [("user", "Buy me a notebook")]}, config)
        pause = waiting_for(graph, config)
        if pause is None:
            raise RuntimeError("the graph finished without pausing for review")
        out(f"Waiting for review of {describe(pause)}")
        aid = pause["approval_id"]
        send_decision(url, review, aid, decide())

        def not_recorded() -> None:
            raise RuntimeError("the merchant did not record the decision")

        decision = wait_for_decision(lambda: recorded_decision(url, review, aid), not_recorded)
        out(f"The merchant recorded {decision}. The scripted model now calls place either way.")
        result = graph.invoke(Command(resume=decision), config)
        if model.unused:
            raise RuntimeError(f"the run ended with {model.unused} scripted steps unused")
        out(f"place: {json.dumps(tool_result(result['messages'], 'place'), ensure_ascii=False)}")
        orders = client.orders()
        out(f"Orders at the merchant: {len(orders)}")
        return orders


def run_live(task: str) -> int:
    url, token = os.environ.get("MERCHANT_URL"), os.environ.get("SELLABLE_AGENT_TOKEN")
    review = os.environ.get("SELLABLE_REVIEW_TOKEN")
    if not url or not token or not review:
        print("Set MERCHANT_URL, SELLABLE_AGENT_TOKEN and SELLABLE_REVIEW_TOKEN from the "
              "merchant's setup.", file=sys.stderr)
        return 2
    try:
        from langchain.chat_models import init_chat_model
    except ImportError:
        print(INSTALL_HINT, file=sys.stderr)
        return 2
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command

    from mcp_server.client import Client
    from mcp_server.frameworks import tools

    base = url.removesuffix("/mcp")
    graph = build_graph(init_chat_model(os.environ.get("MODEL", "openai:gpt-4o-mini")),
                        tools(Client(token, url), "langchain"), InMemorySaver())
    config = {"configurable": {"thread_id": "shop"}}
    result = graph.invoke({"messages": [("user", task)]}, config)
    while (pause := waiting_for(graph, config)) is not None:
        aid = pause["approval_id"]
        print(f"Waiting for review of {describe(pause)}")
        print(f"Approve or deny it in the merchant dashboard ({base}/).")
        decision = wait_for_decision(lambda aid=aid: recorded_decision(base, review, aid),
                                     lambda: input("Press Enter once it is decided: "))
        print(f"The merchant recorded {decision}.")
        result = graph.invoke(Command(resume=decision), config)
    print(answer(result))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if load_framework() is None:
        print(INSTALL_HINT, file=sys.stderr)
        return 2
    if args[:1] == ["--live"]:
        if len(args) < 2:
            print(__doc__)
            return 2
        return run_live(" ".join(args[1:]))
    if args[:1] == ["--decide"] and len(args) == 2 and args[1].upper() in DECISIONS:
        decision = args[1].upper()
        run_offline(lambda: decision)
        return 0
    if args:
        print(__doc__)
        return 2
    run_offline()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
