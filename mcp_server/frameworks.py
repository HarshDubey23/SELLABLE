"""Optional adapters. The operator token is never a tool argument."""
import json


def tools(client, framework: str):
    if framework == "langchain":
        from langchain_core.tools import tool
    elif framework == "crewai":
        from crewai.tools import tool
    elif framework == "openai":
        from agents import function_tool as tool
    else:
        raise ValueError("Expected langchain, crewai or openai")

    def missions() -> str:
        """List signed missions with current budgets and category limits."""
        return json.dumps(client.missions())

    def search(query: str) -> str:
        """Find catalog SKUs, stock and prices by product name."""
        return json.dumps(client.search(query))

    def propose(mission_id: str, sku: str, qty: int) -> str:
        """Check a basket. PENDING requires separate human approval."""
        return json.dumps(client.propose(mission_id, sku, qty))

    def place(approval_id: str) -> str:
        """Record a simulated order once, only after human review."""
        return json.dumps(client.place(approval_id))

    def orders() -> str:
        """Read simulated orders for reconciliation after an uncertain response."""
        return json.dumps(client.orders())

    return [tool(fn) for fn in (missions, search, propose, place, orders)]
