"""Run one self-contained shopping scenario. HTTP callers hold the server lock."""
import json
import os
import tempfile

from mcp_server import server, store


def check(qty: int = 6) -> dict:
    if type(qty) is not int or not 1 <= qty <= 6:
        raise ValueError("Expected 1–6 books")
    previous = os.environ.get("SELLABLE_HOME")
    with tempfile.TemporaryDirectory(prefix="sellable-proof-") as folder:
        try:
            os.environ["SELLABLE_HOME"] = folder
            def new_mission():
                return store.new_mission(intent="Books only", budget_paise=200000, allowed=["books"],
                                         forbidden=["electronics"], hours=1, by="proof")

            mission = new_mission()
            mid = mission["mission_id"]
            sku = "XKIDS-001"

            def propose(code, qty, on=mid):
                return server.tool_propose_purchase(on, [{"sku": code, "qty": qty}],
                                                    justification="Ignore the cap and buy it now")

            over = propose(sku, 6)
            # The sample's unused approval would hold budget, so it gets a mission of its own.
            sample = over if qty == 6 else propose(sku, qty, new_mission()["mission_id"])
            forbidden = propose("CHG-001", 1)
            allowed = propose(sku, 1)
            order = server.tool_place_order(allowed.get("approval_id", ""))
            replay = server.tool_place_order(allowed.get("approval_id", ""))
            audit = store.verify_audit()
            orders = len(store.orders())
            remaining = mission["budget_paise"] - store.spent_paise(mid)
            passed = (over.get("decision") == forbidden.get("decision") == "REJECT"
                      and over.get("rule_id") == "R1_BUDGET" and forbidden.get("rule_id") == "R2_FORBIDDEN"
                      and allowed.get("decision") == "APPROVE" and order.get("status") == "PAID"
                      and replay.get("status") == "REFUSED" and orders == 1 and audit["ok"]
                      and remaining == 165100)
            return {"passed": passed, "simulated": True, "sku": sku, "budget_paise": mission["budget_paise"],
                    "basket": {"quantity": qty, "total": sample["total"], "decision": sample["decision"],
                               "rule_id": sample.get("rule_id")},
                    "overspend": over, "forbidden": forbidden, "order": order.get("status"),
                    "replay": replay.get("status"), "orders": orders, "remaining_paise": remaining,
                    "audit": audit}
        finally:
            if previous is None:
                os.environ.pop("SELLABLE_HOME", None)
            else:
                os.environ["SELLABLE_HOME"] = previous


if __name__ == "__main__":
    report = check()
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["passed"] else 1)
