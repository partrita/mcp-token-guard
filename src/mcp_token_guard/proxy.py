"""A transparent stdio MCP proxy that compresses tool results in flight.

MCP over stdio is newline-delimited JSON-RPC 2.0: the client writes requests to the
server's stdin, the server writes responses to its stdout. This module sits in the middle:

    client  ->  mcp-token-guard  ->  real MCP server

Requests pass through untouched. Responses are inspected and, when one is a result carrying
a JSON text block (or a ``structuredContent`` object), the payload is reloaded, compressed
and written back as compact JSON. Protocol fields — ``jsonrpc``, ``id``, ``content``,
``type``, ``isError`` — are never removed, so the client sees a normal MCP response; only
the JSON inside the text block is smaller.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, BinaryIO, TextIO

from .compress import Policy, compress_json, compress_text
from .tokens import resolve_method


@dataclass
class ProxyReport:
    compressed: int = 0
    before_tokens: int = 0
    after_tokens: int = 0
    method: str = ""

    def add(self, *, before: int, after: int) -> None:
        self.compressed += 1
        self.before_tokens += before
        self.after_tokens += after

    @property
    def saved_pct(self) -> float:
        if not self.before_tokens:
            return 0.0
        saved = self.before_tokens - self.after_tokens
        return round(100.0 * saved / self.before_tokens, 1)

    def as_dict(self) -> dict[str, Any]:
        return {
            "compressed_messages": self.compressed,
            "before_tokens": self.before_tokens,
            "after_tokens": self.after_tokens,
            "saved_tokens": self.before_tokens - self.after_tokens,
            "saved_pct": self.saved_pct,
            "token_method": self.method,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Proxy:
    def __init__(
        self,
        command: list[str],
        *,
        policy: Policy | None = None,
        method: str = "auto",
        quiet: bool = False,
        stats_file: str | None = None,
        compress_structured: bool = False,
        drain_timeout: float = 2.0,
        report: TextIO | None = None,
    ) -> None:
        if not command:
            raise ValueError("No command given. Usage: mcp-token-guard -- <command> [args…]")
        self.command = command
        self.policy = policy or Policy()
        self.method = method
        self.token_method = resolve_method(method)
        self.quiet = quiet
        self.stats_file = stats_file
        self.compress_structured = compress_structured
        self.drain_timeout = drain_timeout
        self.report_stream = report or sys.stderr
        self.report = ProxyReport()
        self._pending: dict[Any, str] = {}
        self._lock = threading.Lock()

    # -- request side -----------------------------------------------------

    def _remember(self, message: dict[str, Any]) -> None:
        if "id" in message and "method" in message:
            with self._lock:
                self._pending[message["id"]] = str(message["method"])

    def _method_for(self, message: dict[str, Any]) -> str | None:
        with self._lock:
            return self._pending.pop(message.get("id"), None)

    # -- response side ----------------------------------------------------

    def process_line(self, line: str) -> str:
        stripped = line.strip()
        if not stripped or not stripped.startswith("{"):
            return line
        try:
            message = json.loads(stripped)
        except ValueError:
            return line
        if not isinstance(message, dict):
            return line
        method = self._method_for(message) if "id" in message else None
        if "result" not in message:
            return line
        method = method or "unknown"
        changed = self._compress_message(message, method)
        if not changed:
            return line
        return json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"

    def _compress_message(self, message: dict[str, Any], method: str) -> bool:
        result = message.get("result")
        if not isinstance(result, dict):
            return False
        before = 0
        after = 0
        touched = False

        content = result.get("content")
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict) or item.get("type") != "text":
                    continue
                text = item.get("text")
                if not isinstance(text, str):
                    continue
                outcome = compress_text(text, self.policy, method=self.token_method)
                if outcome.changed:
                    item["text"] = outcome.text
                    before += outcome.stats.before_tokens
                    after += outcome.stats.after_tokens
                    touched = True

        structured = result.get("structuredContent")
        if self.compress_structured and isinstance(structured, (dict, list)):
            compressed, changes, stats = compress_json(
                structured, self.policy, method=self.token_method
            )
            if changes.touched and stats.after_tokens < stats.before_tokens:
                result["structuredContent"] = compressed
                before += stats.before_tokens
                after += stats.after_tokens
                touched = True

        if not touched:
            return False
        self.report.method = self.token_method
        self.report.add(before=before, after=after)
        self._log(method, message.get("id"), before, after)
        return True

    def _log(self, method: str, message_id: Any, before: int, after: int) -> None:
        saved = round(100.0 * (before - after) / before, 1) if before else 0.0
        if not self.quiet and before:
            print(
                f"[mcp-token-guard] {method} id={message_id} "
                f"{before}→{after} tokens (-{saved}%)",
                file=self.report_stream,
                flush=True,
            )
        if self.stats_file:
            entry = {
                "ts": _now(),
                "method": method,
                "id": message_id,
                "before_tokens": before,
                "after_tokens": after,
                "saved_pct": saved,
                "token_method": self.token_method,
            }
            try:
                with open(self.stats_file, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError as exc:
                print(f"[mcp-token-guard] cannot write stats file: {exc}", file=self.report_stream)

    # -- plumbing ---------------------------------------------------------

    def _pump_stdin(self, child: subprocess.Popen[bytes], source: BinaryIO) -> None:
        assert child.stdin is not None
        try:
            for raw in iter(source.readline, b""):
                try:
                    message = json.loads(raw)
                    if isinstance(message, dict):
                        self._remember(message)
                except ValueError:
                    pass
                child.stdin.write(raw)
                child.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass
        finally:
            # The client is done, but the server may still be answering the last request.
            # Give it a moment before closing stdin, or that answer is lost.
            self._drain()
            try:
                child.stdin.close()
            except OSError:
                pass

    def _drain(self) -> None:
        deadline = time.monotonic() + self.drain_timeout
        while time.monotonic() < deadline:
            with self._lock:
                if not self._pending:
                    return
            time.sleep(0.01)

    def _relay_stdout(self, child: subprocess.Popen[bytes], sink: BinaryIO) -> None:
        assert child.stdout is not None
        for raw in iter(child.stdout.readline, b""):
            text = raw.decode("utf-8", errors="replace")
            out = self.process_line(text)
            try:
                sink.write(out.encode("utf-8"))
                sink.flush()
            except (BrokenPipeError, ValueError):
                return

    def run(self) -> int:
        # The child inherits our stderr so its own logs stay visible to the human.
        child = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
        )
        pump = threading.Thread(
            target=self._pump_stdin, args=(child, sys.stdin.buffer), daemon=True
        )
        pump.start()
        try:
            self._relay_stdout(child, sys.stdout.buffer)
        except KeyboardInterrupt:
            child.terminate()
        finally:
            pump.join(timeout=1)
            if child.poll() is None:
                child.terminate()
            code = child.wait()
        if not self.quiet and self.report.compressed:
            print(
                f"[mcp-token-guard] total {self.report.before_tokens}→"
                f"{self.report.after_tokens} tokens "
                f"(-{self.report.saved_pct}%) over {self.report.compressed} "
                f"message{'s' if self.report.compressed != 1 else ''}",
                file=self.report_stream,
                flush=True,
            )
        return code if code is not None else 0

    def describe(self) -> dict[str, Any]:
        return {"command": " ".join(self.command), **self.report.as_dict()}
