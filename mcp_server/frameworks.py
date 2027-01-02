"""Optional adapters. The operator token is never a tool argument."""
import json
from typing import Any

_INSTALL_EXTRAS = {
    "langchain": "langchain",
    "crewai": "crewai",
    "openai": "openai-agents",
}


def tools(client: Any, framework: str) -> list[Any]:
    try:
        if framework == "langchain":
            from langchain_core.tools import tool
        elif framework == "crewai":
            from crewai.tools import tool
        elif framework == "openai":
            from agents import function_tool as tool
        else:
            raise ValueError("Expected langchain, crewai or openai")
    except ImportError as exc:
        extra = _INSTALL_EXTRAS[framework]
        raise ImportError(
            f"The {framework!r} adapter requires optional dependencies. "
            f'Install them with: pip install "sellable-mcp[{extra}]"'
        ) from exc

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
