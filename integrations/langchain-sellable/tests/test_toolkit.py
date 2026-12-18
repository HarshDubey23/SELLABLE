"""Run from a SELLABLE checkout: the merchant fixture lives in examples/merchant_check.py."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from langchain_core.tools import BaseTool  # noqa: E402
from langchain_sellable import SellableToolkit  # noqa: E402

from examples.merchant_check import AGENT, review, service  # noqa: E402

MONEY_FIELDS = {"amount", "amount_inr", "price", "payee", "budget", "total"}


@pytest.fixture
def merchant(tmp_path):
    with service(str(tmp_path), "csv", str(ROOT / "examples" / "shop.csv")) as (url, _):
        yield url


def test_from_token_rejects_a_public_endpoint():
    with pytest.raises(ValueError):
        SellableToolkit.from_token("token", "https://example.com/mcp")


def test_from_token_reads_the_environment(monkeypatch):
    monkeypatch.delenv("SELLABLE_AGENT_TOKEN", raising=False)
    with pytest.raises(ValueError):
        SellableToolkit.from_token()


def test_tools_never_take_money_fields(merchant):
    tools = SellableToolkit.from_token(AGENT, merchant + "/mcp").get_tools()
    assert all(isinstance(t, BaseTool) for t in tools)
    assert {t.name for t in tools} == {"missions", "search", "propose", "place", "orders"}
    for t in tools:
        assert not MONEY_FIELDS & set(t.args), t.name


def test_order_needs_a_human_approval(merchant, monkeypatch):
    monkeypatch.setenv("SELLABLE_AGENT_TOKEN", AGENT)
    tools = {t.name: t for t in SellableToolkit.from_token(url=merchant + "/mcp").get_tools()}

    mission = json.loads(tools["missions"].invoke({}))[0]["mission_id"]
    assert json.loads(tools["search"].invoke({"query": "notebook"}))[0]["sku"] == "PAD-21"

    forbidden = json.loads(tools["propose"].invoke({"mission_id": mission, "sku": "USB-32", "qty": 1}))
    assert forbidden["rule_id"] == "R2_FORBIDDEN"

    proposal = json.loads(tools["propose"].invoke({"mission_id": mission, "sku": "PAD-21", "qty": 1}))
    assert proposal["decision"] == "PENDING"
    approval = proposal["approval_id"]

    assert json.loads(tools["place"].invoke({"approval_id": approval}))["status"] == "REFUSED"
    review(merchant, approval, "APPROVED")
    assert json.loads(tools["place"].invoke({"approval_id": approval}))["status"] == "PAID"
    assert json.loads(tools["place"].invoke({"approval_id": approval}))["status"] != "PAID"
    assert len(json.loads(tools["orders"].invoke({}))) == 1
