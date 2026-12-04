"""mcp-token-guard — shrink MCP tool results and measure the tokens it saved.

Library use:

    from mcp_token_guard import Policy, compress_text, measure

    result = compress_text(tool_text, Policy(max_string_chars=300, max_items=10))
    print(result.stats.saved_pct)

Or transparently, in front of any stdio MCP server:

    mcp-token-guard -- uvx some-mcp-server
"""

from __future__ import annotations

from .compress import (
    Changes,
    CompressionResult,
    Policy,
    TokenStats,
    compress_json,
    compress_text,
    measure,
)
from .tokens import count_tokens, heuristic_tokens, resolve_method

__version__ = "0.1.0"

#: Backwards-friendly alias: the heuristic counter is the one that always works.
estimate_tokens = heuristic_tokens

__all__ = [
    "Changes",
    "CompressionResult",
    "Policy",
    "TokenStats",
    "compress_json",
    "compress_text",
    "count_tokens",
    "estimate_tokens",
    "heuristic_tokens",
    "measure",
    "resolve_method",
    "__version__",
]
