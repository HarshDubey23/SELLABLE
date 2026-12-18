"""LangChain's standard unit tests for one SELLABLE tool, with a stub client (no server)."""
from langchain_core.tools import BaseTool
from langchain_tests.unit_tests import ToolsUnitTests

from mcp_server.frameworks import tools


class StubClient:
    def search(self, query):
        return [{"sku": "PAD-21", "name": query}]


class TestSearchTool(ToolsUnitTests):
    @property
    def tool_constructor(self) -> BaseTool:
        return tools(StubClient(), "langchain")[1]

    @property
    def tool_invoke_params_example(self) -> dict:
        return {"query": "notebook"}
