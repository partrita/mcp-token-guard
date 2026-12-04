"""Allow `python -m mcp_token_guard` to behave like the `mcp-token-guard` script."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
