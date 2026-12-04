"""The proxy: message handling in isolation, then a real subprocess MCP server."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from mcp_token_guard import Policy
from mcp_token_guard.proxy import Proxy, ProxyReport

TOY = Path(__file__).parent / "fixtures" / "toy_server.py"


def _response(result: dict, *, method: str = "tools/call", id_: int = 7) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": id_, "result": result})


def _remember(proxy: Proxy, id_: int = 7, method: str = "tools/call") -> None:
    proxy._remember({"jsonrpc": "2.0", "id": id_, "method": method})


def test_json_text_block_is_compressed_and_protocol_fields_survive() -> None:
    payload = {"results": [{"id": "1", "title": "t", "abstract": "a" * 800, "doi": None}]}
    line = _response(
        {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}
    )
    proxy = Proxy([sys.executable, "-c", "pass"], policy=Policy(max_string_chars=100))
    _remember(proxy)
    out = json.loads(proxy.process_line(line))
    assert out["jsonrpc"] == "2.0"
    assert out["id"] == 7
    assert out["result"]["isError"] is False
    text = out["result"]["content"][0]["text"]
    assert out["result"]["content"][0]["type"] == "text"
    assert json.loads(text)["results"][0]["abstract"].endswith("…")
    assert "doi" not in json.loads(text)["results"][0]
    assert proxy.report.compressed == 1
    assert proxy.report.saved_pct > 0


def test_plain_text_blocks_are_left_alone() -> None:
    line = _response({"content": [{"type": "text", "text": "pong"}]})
    proxy = Proxy([sys.executable, "-c", "pass"])
    assert proxy.process_line(line) == line
    assert proxy.report.compressed == 0


def test_error_responses_and_notifications_pass_through() -> None:
    proxy = Proxy([sys.executable, "-c", "pass"])
    error = '{"jsonrpc":"2.0","id":9,"error":{"code":-32601,"message":"nope"}}'
    note = '{"jsonrpc":"2.0","method":"notifications/message","params":{"level":"info"}}'
    assert proxy.process_line(error) == error
    assert proxy.process_line(note) == note


def test_tools_list_is_never_touched() -> None:
    line = _response(
        {"tools": [{"name": "big", "description": "d", "inputSchema": {}}]}, method="tools/list"
    )
    proxy = Proxy([sys.executable, "-c", "pass"])
    assert proxy.process_line(line) == line


def test_structured_content_is_opt_in() -> None:
    payload = {"results": [{"id": "1", "abstract": "a" * 900}]}
    line = _response(
        {"content": [], "structuredContent": payload}
    )
    default = Proxy([sys.executable, "-c", "pass"], policy=Policy(max_string_chars=80))
    assert default.process_line(line) == line

    opted_in = Proxy(
        [sys.executable, "-c", "pass"],
        policy=Policy(max_string_chars=80),
        compress_structured=True,
    )
    out = json.loads(opted_in.process_line(line))
    assert out["result"]["structuredContent"]["results"][0]["abstract"].endswith("…")


def test_stats_file_gets_one_json_line_per_call(tmp_path: Path) -> None:
    stats_path = tmp_path / "stats.jsonl"
    payload = {"results": [{"abstract": "a" * 900}]}
    line = _response({"content": [{"type": "text", "text": json.dumps(payload)}]})
    proxy = Proxy(
        [sys.executable, "-c", "pass"],
        policy=Policy(max_string_chars=100),
        stats_file=str(stats_path),
        quiet=True,
    )
    _remember(proxy)
    proxy.process_line(line)
    entries = [json.loads(row) for row in stats_path.read_text().splitlines()]
    assert len(entries) == 1
    assert entries[0]["method"] == "tools/call"
    assert entries[0]["saved_pct"] > 0
    assert entries[0]["token_method"] in {"heuristic", "tiktoken"}


def test_proxy_report_totals() -> None:
    report = ProxyReport()
    report.add(before=100, after=40)
    report.add(before=100, after=60)
    assert report.before_tokens == 200
    assert report.saved_pct == 50.0
    assert report.as_dict()["compressed_messages"] == 2


def test_proxy_requires_a_command() -> None:
    with pytest.raises(ValueError):
        Proxy([])


def _run_proxy(
    args: list[str], requests: list[dict], target: Path = TOY
) -> tuple[dict[int, dict], str, str]:
    import subprocess

    process = subprocess.Popen(
        [sys.executable, "-m", "mcp_token_guard", *args, "--", sys.executable, str(target)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    payload = "".join(json.dumps(request) + "\n" for request in requests)
    try:
        stdout, stderr = process.communicate(payload, timeout=60)
    except subprocess.TimeoutExpired:  # pragma: no cover - failure path
        process.kill()
        raise
    answers = {}
    bad = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            bad.append(line)
            continue
        answers[message["id"]] = message
    if bad:
        stderr += "\nnon-JSON output: " + " | ".join(bad[:3])
    return answers, stderr, stdout


REQUESTS = [
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "big"}},
    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "ping"}},
]


def test_end_to_end_through_a_real_subprocess_server() -> None:
    answers, stderr, _stdout = _run_proxy([], REQUESTS)
    assert set(answers) == {1, 2, 3, 4}, stderr
    assert answers[1]["result"]["serverInfo"]["name"] == "toy-server"
    assert [tool["name"] for tool in answers[2]["result"]["tools"]] == ["big", "ping"]

    text = answers[3]["result"]["content"][0]["text"]
    payload = json.loads(text)
    assert len(payload["results"]) == 21  # 20 kept + the omission marker
    assert payload["results"][-1] == "... +10 more"
    assert len(payload["results"][0]["abstract"]) == 400
    assert payload["results"][0]["abstract"].endswith("…")
    assert "doi" not in payload["results"][0]
    assert "facets" not in payload
    assert payload["debug"]["trace"].endswith("…")
    assert answers[3]["result"]["isError"] is False
    structured = answers[3]["result"]["structuredContent"]
    assert len(structured["results"]) == 30  # untouched unless --compress-structured
    assert len(structured["results"][0]["abstract"]) > 400

    assert answers[4]["result"]["content"][0]["text"] == "pong"
    assert "tools/call id=3" in stderr
    assert "total" in stderr


def test_end_to_end_with_policy_flags_and_stats_file(tmp_path: Path) -> None:
    stats_path = tmp_path / "proxy.jsonl"
    answers, stderr, _stdout = _run_proxy(
        [
            "--max-items",
            "5",
            "--max-string-chars",
            "50",
            "--drop-key",
            "debug",
            "--stats-file",
            str(stats_path),
        ],
        REQUESTS,
    )
    payload = json.loads(answers[3]["result"]["content"][0]["text"])
    assert payload["results"][-1] == "... +25 more"
    assert "debug" not in payload
    assert len(payload["results"][0]["abstract"]) == 50
    entries = [json.loads(row) for row in stats_path.read_text().splitlines()]
    assert entries and entries[0]["method"] == "tools/call"
    assert entries[0]["before_tokens"] > entries[0]["after_tokens"]
    assert "id=3" in stderr


SDK_SERVER = Path(__file__).parent / "fixtures" / "sdk_server.py"


def _read_until(handle, wanted: set[int], timeout: float = 60.0) -> dict[int, dict]:
    """Read response lines until every wanted id has arrived (a real client behaviour)."""
    import select
    import time

    answers: dict[int, dict] = {}
    deadline = time.monotonic() + timeout
    while wanted - set(answers):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        ready, _, _ = select.select([handle], [], [], remaining)
        if not ready:
            continue
        line = handle.readline()
        if not line:
            break
        message = json.loads(line)
        if "id" in message:
            answers[message["id"]] = message
    return answers


def test_proxy_works_with_the_official_sdk_server() -> None:
    """The official SDK enforces the initialize handshake, so behave like a real client."""
    import subprocess

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "mcp_token_guard",
            "--max-items",
            "10",
            "--",
            sys.executable,
            str(SDK_SERVER),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert process.stdin is not None and process.stdout is not None
    answers: dict[int, dict] = {}
    try:
        process.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "0"},
                    },
                }
            )
            + "\n"
        )
        process.stdin.flush()
        answers.update(_read_until(process.stdout, {1}))

        process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        process.stdin.write(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "big", "arguments": {"count": 25}},
                }
            )
            + "\n"
        )
        process.stdin.flush()
        answers.update(_read_until(process.stdout, {2}))
    finally:
        process.stdin.close()
        process.wait(timeout=60)
        stderr = process.stderr.read() if process.stderr else ""

    assert 1 in answers and 2 in answers, f"stderr={stderr!r}"
    assert answers[2]["result"]["isError"] is False
    payload = json.loads(answers[2]["result"]["content"][0]["text"])
    assert len(payload["results"]) == 11
    assert payload["results"][-1] == "... +15 more"
    assert len(payload["results"][0]["abstract"]) == 400
    assert "doi" not in payload["results"][0]
    assert "id=2" in stderr
