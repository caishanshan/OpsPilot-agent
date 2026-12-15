"""Lightweight MCP stdio client for invoking OpsPilot business tools."""

from pathlib import Path
import sys
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
_MCP_SERVER_SCRIPT = _PROJECT_ROOT / "mcp_server" / "biz_tools_server.py"


async def call_biz_mcp_tool(tool_name: str, arguments: dict[str, Any]) -> str:
    """Invoke a tool on the local biz_tools_server over MCP stdio transport."""
    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(_MCP_SERVER_SCRIPT)],
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments=arguments)
            texts = [getattr(block, "text", str(block)) for block in result.content]
            return "\n".join(texts)
