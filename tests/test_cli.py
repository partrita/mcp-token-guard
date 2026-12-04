"""The command line: demo, compress, measure, and the '--' proxy entry point."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mcp_token_guard", *args],
        cwd=ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_demo_reports_real_savings() -> None:
    result = run_cli("demo")
    assert result.returncode == 0, result.stderr
    assert "input" in result.stdout and "saved" in result.stdout
    assert "%" in result.stdout


def test_compress_file_prints_json_and_stats(tmp_path: Path) -> None:
    source = tmp_path / "payload.json"
    payload = {"results": [{"id": "1", "abstract": "a" * 900, "doi": None}]}
    source.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    result = run_cli("compress", str(source))
    assert result.returncode == 0, result.stderr
    compressed = json.loads(result.stdout)
    assert compressed["results"][0]["abstract"].endswith("…")
    assert "doi" not in compressed["results"][0]
    stats = json.loads(result.stderr.strip().splitlines()[-1])
    assert stats["before_tokens"] > stats["after_tokens"]
    assert stats["saved_pct"] > 0


def test_compress_from_stdin() -> None:
    result = run_cli("compress", stdin='{"a": null, "b": "", "c": [1, 2]}')
    assert result.returncode == 0
    assert json.loads(result.stdout) == {"c": [1, 2]}


def test_report_only_prints_stats_alone() -> None:
    result = run_cli("compress", "--report-only", stdin='{"a": "x"}')
    assert result.returncode == 0
    assert json.loads(result.stdout)["before_chars"] > 0


def test_measure_does_not_print_the_payload() -> None:
    result = run_cli("measure", stdin='{"results": [{"a": "' + "b" * 500 + '"}]}')
    assert result.returncode == 0
    stats = json.loads(result.stdout)
    assert stats["before_tokens"] > stats["after_tokens"]
    assert "results" not in result.stdout


def test_cli_policy_flags() -> None:
    payload = json.dumps({"items": list(range(30)), "debug": {"x": 1}})
    result = run_cli(
        "compress", "--max-items", "3", "--drop-key", "debug", "--report-only", stdin=payload
    )
    assert result.returncode == 0, result.stderr
    compressed = run_cli("compress", "--max-items", "3", "--drop-key", "debug", stdin=payload)
    body = json.loads(compressed.stdout)
    assert body["items"] == [0, 1, 2, "... +27 more"]
    assert "debug" not in body


def test_conflicting_key_flags_are_reported_cleanly() -> None:
    result = run_cli("compress", "--drop-key", "a", "--keep-key", "b", stdin="{}")
    assert result.returncode == 2
    assert "either drop_keys or keep_keys" in result.stderr
    assert "Traceback" not in result.stderr


def test_proxy_mode_needs_a_command() -> None:
    result = run_cli("--")
    assert result.returncode == 2
    assert "no command" in result.stderr


def test_version() -> None:
    result = run_cli("--version")
    assert result.returncode == 0
    assert "mcp-token-guard" in result.stdout
