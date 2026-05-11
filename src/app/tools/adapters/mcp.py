"""MCP tool adapter — wraps MCP server tools as LangChain BaseTools.

v1: not used (all tools are local). Placeholder for future MCP tool servers.
"""

from langchain_core.tools import BaseTool


async def build_mcp_tools(server_name: str, server_config: dict) -> list[BaseTool]:
    from langchain_mcp_adapters.client import MultiServerMCPClient

    client = MultiServerMCPClient({server_name: server_config})
    return await client.get_tools()
