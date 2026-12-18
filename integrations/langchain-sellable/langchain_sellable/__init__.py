"""LangChain toolkit for SELLABLE's private merchant endpoint."""
from __future__ import annotations

import os

from langchain_core.tools import BaseTool, BaseToolkit
from pydantic import ConfigDict

from mcp_server.client import DEFAULT_MCP_URL, Client
from mcp_server.frameworks import tools

__all__ = ["SellableToolkit"]


class SellableToolkit(BaseToolkit):
    """Tools that let an agent search, propose and place simulated orders.

    The agent never supplies a price, payee or budget. The server prices each
    basket, checks it against the mission a human signed and holds it for a
    separate human approval before an order can be placed.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    client: Client

    @classmethod
    def from_token(cls, token: str | None = None, url: str = DEFAULT_MCP_URL) -> SellableToolkit:
        """Connect with an agent token, read from SELLABLE_AGENT_TOKEN when omitted."""
        token = token or os.environ.get("SELLABLE_AGENT_TOKEN", "")
        return cls(client=Client(token, url))

    def get_tools(self) -> list[BaseTool]:
        return tools(self.client, "langchain")
