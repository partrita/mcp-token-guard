"""A tiny stdio JSON-RPC server used to test the proxy end to end.

It speaks enough MCP to answer ``initialize``, ``tools/list`` and ``tools/call``, and one
tool returns a deliberately bloated JSON payload (nulls, empty fields, 30-item arrays and
1.5 KB abstracts) so compression has something to do.
"""

from __future__ import annotations

import json
import sys

ABSTRACT = (
    "Protein language models are trained on large unlabelled sequence corpora and have "
    "been proposed as general-purpose encoders for structure, function and developability "
    "prediction. " * 8
).strip()

BIG = {
    "query": "protein language model",
    "results": [
        {
            "source": "biorxiv",
            "id": f"PPR{1300000 + index}",
            "title": f"Paper number {index} about protein language models",
            "abstract": ABSTRACT,
            "authors": ["Park J.", "Kim M.", "Chen A."],
            "doi": None,
            "note": "",
            "score": round(0.9 - index * 0.01, 2),
            "links": {"pdf": f"https://example.org/{index}.pdf", "alt": None},
        }
        for index in range(30)
    ],
    "debug": {"trace": "x" * 3000, "elapsed_ms": 412},
    "facets": [],
    "paging": {"page": 1, "next": None, "total": 30},
}


def _respond(message_id: object, result: dict) -> None:
    print(json.dumps({"jsonrpc": "2.0", "id": message_id, "result": result}), flush=True)


def _error(message_id: object, code: int, message: str) -> None:
    body = {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}
    print(json.dumps(body), flush=True)


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if "id" not in message:
            continue  # notification
        method = message.get("method")
        if method == "initialize":
            _respond(
                message["id"],
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "toy-server", "version": "0.0.1"},
                },
            )
        elif method == "tools/list":
            _respond(
                message["id"],
                {
                    "tools": [
                        {"name": "big", "description": "A big JSON payload", "inputSchema": {}},
                        {"name": "ping", "description": "Plain text", "inputSchema": {}},
                    ]
                },
            )
        elif method == "tools/call":
            name = (message.get("params") or {}).get("name")
            if name == "big":
                _respond(
                    message["id"],
                    {
                        "content": [{"type": "text", "text": json.dumps(BIG)}],
                        "structuredContent": BIG,
                        "isError": False,
                    },
                )
            elif name == "ping":
                _respond(message["id"], {"content": [{"type": "text", "text": "pong"}]})
            else:
                _error(message["id"], -32601, f"unknown tool {name}")
        else:
            _error(message["id"], -32601, f"unknown method {method}")


if __name__ == "__main__":
    main()
