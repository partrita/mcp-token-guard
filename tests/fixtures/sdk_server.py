"""A real MCP server built with the official Python SDK, used to check proxy compatibility."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("sdk-toy", instructions="Test server for mcp-token-guard.")


@mcp.tool()
def big(count: int = 25) -> dict:
    """Return a bulky JSON payload of the kind a search tool returns."""
    abstract = (
        "A long abstract that no client needs in full when it is only scanning results. " * 6
    )
    return {
        "query": "protein language model",
        "count": count,
        "results": [
            {
                "id": f"PPR{index}",
                "title": f"Result {index}",
                "abstract": abstract,
                "doi": None,
                "note": "",
            }
            for index in range(count)
        ],
        "debug": {"trace": "y" * 2000},
    }


if __name__ == "__main__":
    mcp.run()
