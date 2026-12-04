"""Command line interface.

    mcp-token-guard -- <command> [args…]     proxy an MCP stdio server
    mcp-token-guard compress [FILE]          compress a JSON file (or stdin)
    mcp-token-guard measure [FILE]           only report before/after tokens
    mcp-token-guard demo                     measure the bundled sample response
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from importlib import resources
from typing import Any

from . import __version__
from .compress import Policy, compress_text, human_bytes, measure
from .proxy import Proxy

PROG = "mcp-token-guard"


def _policy_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("compression")
    group.add_argument(
        "--max-string-chars",
        type=int,
        default=400,
        help="Trim strings longer than this many characters (0 = never). Default: 400.",
    )
    group.add_argument(
        "--max-items",
        type=int,
        default=20,
        help="Keep at most this many items per array (0 = all). Default: 20.",
    )
    group.add_argument(
        "--drop-key",
        action="append",
        default=[],
        metavar="KEY",
        help="Remove this key wherever it appears (repeatable).",
    )
    group.add_argument(
        "--keep-key",
        action="append",
        default=[],
        metavar="KEY",
        help="Keep only these keys in every object (repeatable; replaces dropping).",
    )
    group.add_argument(
        "--keep-null",
        action="store_true",
        help="Keep null and empty values instead of dropping them.",
    )
    group.add_argument(
        "--pretty",
        action="store_true",
        help="Re-indent the output instead of compact JSON (usually larger).",
    )
    group.add_argument(
        "--token-method",
        choices=["auto", "heuristic", "tiktoken"],
        default="auto",
        help="How to count tokens. Default: auto (tiktoken when installed).",
    )


def _policy_from(args: argparse.Namespace) -> Policy:
    return Policy(
        max_string_chars=args.max_string_chars,
        max_items=args.max_items,
        drop_null=not args.keep_null,
        drop_empty=not args.keep_null,
        compact=not args.pretty,
        drop_keys=frozenset(args.drop_key),
        keep_keys=frozenset(args.keep_key),
    )


def _read_text(path: str | None) -> str:
    if path is None or path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _print_stats(stats: Any, stream: Any = sys.stderr) -> None:
    print(json.dumps(stats.as_dict(), ensure_ascii=False), file=stream)


def _add_proxy_args(parser: argparse.ArgumentParser) -> None:
    _policy_args(parser)
    parser.add_argument(
        "--compress-structured",
        action="store_true",
        help=(
            "Also compress result.structuredContent. Off by default: a client that "
            "validates structuredContent against an output schema would reject a trimmed "
            "version."
        ),
    )
    parser.add_argument("--stats-file", metavar="PATH", help="Append one JSON line per call.")
    parser.add_argument("--quiet", action="store_true", help="Do not print per-call stats.")


def build_main_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Compress MCP tool results and measure the tokens saved.",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    compress_parser = sub.add_parser("compress", help="Compress a JSON file or stdin.")
    compress_parser.add_argument("file", nargs="?", help="JSON file, or omit for stdin.")
    compress_parser.add_argument(
        "--report-only", action="store_true", help="Print only the stats, not the JSON."
    )
    _policy_args(compress_parser)

    measure_parser = sub.add_parser("measure", help="Report before/after tokens only.")
    measure_parser.add_argument("file", nargs="?", help="JSON file, or omit for stdin.")
    _policy_args(measure_parser)

    demo_parser = sub.add_parser("demo", help="Measure the bundled sample tool response.")
    _policy_args(demo_parser)
    return parser


def build_proxy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"{PROG} --",
        description="Proxy an MCP stdio server and compress its tool results.",
        usage=f"{PROG} [options] -- <command> [args…]",
    )
    _add_proxy_args(parser)
    return parser


def sample_payload() -> dict[str, Any]:
    text = (
        resources.files("mcp_token_guard")
        .joinpath("data/sample_tool_result.json")
        .read_text(encoding="utf-8")
    )
    return json.loads(text)


def run_demo(policy: Policy, method: str) -> int:
    payload = sample_payload()
    before_text = json.dumps(payload, ensure_ascii=False, indent=2)
    result = compress_text(before_text, policy, method=method)
    stats = result.stats
    print("Sample: a real search_papers tool result from paper-radar-mcp")
    print(f"  input   {stats.before_tokens:>7} tokens  ({human_bytes(stats.before_chars)})")
    print(f"  output  {stats.after_tokens:>7} tokens  ({human_bytes(stats.after_chars)})")
    print(f"  saved   {stats.saved_tokens:>7} tokens  ({stats.saved_pct}%)")
    print(f"  method  {stats.method}, policy: {policy.max_string_chars} chars, "
          f"{policy.max_items} items")
    changes = result.changes.as_dict()
    print("  changes " + ", ".join(f"{key}={value}" for key, value in changes.items() if value))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if "--" in args_list:
        split = args_list.index("--")
        options, command = args_list[:split], args_list[split + 1 :]
        if not command:
            print(f"{PROG}: no command after '--'.", file=sys.stderr)
            return 2
        args = build_proxy_parser().parse_args(options)
        try:
            policy = _policy_from(args)
        except ValueError as exc:
            print(f"{PROG}: {exc}", file=sys.stderr)
            return 2
        proxy = Proxy(
            command,
            policy=policy,
            method=args.token_method,
            quiet=args.quiet,
            stats_file=args.stats_file,
            compress_structured=args.compress_structured,
        )
        return proxy.run()

    parser = build_main_parser()
    args = parser.parse_args(args_list)
    try:
        policy = _policy_from(args)
    except ValueError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2

    if args.command == "demo":
        return run_demo(policy, args.token_method)

    text = _read_text(args.file)
    if args.command == "measure":
        before_text = text
        result = compress_text(text, policy, method=args.token_method)
        stats = measure(before_text, result.text, args.token_method)
        _print_stats(stats, sys.stdout)
        return 0

    result = compress_text(text, policy, method=args.token_method)
    if args.report_only:
        _print_stats(result.stats, sys.stdout)
    else:
        sys.stdout.write(result.text.rstrip("\n") + "\n")
        _print_stats(result.stats, sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
