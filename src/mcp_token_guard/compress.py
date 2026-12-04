"""The JSON compression engine and its before/after measurement.

``compress_text`` is pure: give it the text of a tool result (pretty-printed or not) and it
returns the smallest faithful-enough JSON it can, plus how much it saved. ``measure`` turns
two texts into a :class:`TokenStats` record.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any

from .tokens import count_tokens, resolve_method

DEFAULT_MAX_STRING_CHARS = 400
DEFAULT_MAX_ITEMS = 20
DEFAULT_MAX_DEPTH = 12
OMITTED_TEMPLATE = "... +{count} more"


@dataclass(frozen=True)
class Policy:
    """What to keep and what to cut.

    ``keep_keys``, when set, keeps only those keys in objects that are array items — the
    records of a result list — while the envelope around them is left alone.
    ``drop_keys`` removes those keys wherever they appear (e.g. ``"debug"``, ``"raw"``).
    """

    max_string_chars: int = DEFAULT_MAX_STRING_CHARS
    max_items: int = DEFAULT_MAX_ITEMS
    max_depth: int = DEFAULT_MAX_DEPTH
    drop_null: bool = True
    drop_empty: bool = True
    compact: bool = True
    drop_keys: frozenset[str] = frozenset()
    keep_keys: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.max_string_chars < 0:
            raise ValueError("max_string_chars must be >= 0")
        if self.max_items < 0:
            raise ValueError("max_items must be >= 0")
        if self.max_depth < 1:
            raise ValueError("max_depth must be >= 1")
        if self.drop_keys and self.keep_keys:
            raise ValueError("Use either drop_keys or keep_keys, not both")

    def with_overrides(self, **kwargs: Any) -> Policy:
        return replace(self, **kwargs)


@dataclass
class Changes:
    """What the engine did, for logs and tests."""

    strings_trimmed: int = 0
    items_dropped: int = 0
    keys_dropped: int = 0
    empty_dropped: int = 0
    depth_cut: int = 0

    @property
    def touched(self) -> bool:
        return any((self.strings_trimmed, self.items_dropped, self.keys_dropped,
                    self.empty_dropped, self.depth_cut))

    def as_dict(self) -> dict[str, int]:
        return {
            "strings_trimmed": self.strings_trimmed,
            "items_dropped": self.items_dropped,
            "keys_dropped": self.keys_dropped,
            "empty_dropped": self.empty_dropped,
            "depth_cut": self.depth_cut,
        }


@dataclass(frozen=True)
class TokenStats:
    before_tokens: int
    after_tokens: int
    before_chars: int
    after_chars: int
    method: str

    @property
    def saved_tokens(self) -> int:
        return self.before_tokens - self.after_tokens

    @property
    def saved_pct(self) -> float:
        if not self.before_tokens:
            return 0.0
        return round(100.0 * self.saved_tokens / self.before_tokens, 1)

    @property
    def ratio(self) -> float:
        return round(self.after_tokens / self.before_tokens, 3) if self.before_tokens else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "before_tokens": self.before_tokens,
            "after_tokens": self.after_tokens,
            "saved_tokens": self.saved_tokens,
            "saved_pct": self.saved_pct,
            "ratio": self.ratio,
            "before_chars": self.before_chars,
            "after_chars": self.after_chars,
            "token_method": self.method,
        }

    def line(self) -> str:
        return (
            f"{self.before_tokens}→{self.after_tokens} tokens "
            f"(-{self.saved_pct}%, {self.saved_tokens} saved, {self.method})"
        )


@dataclass
class CompressionResult:
    """The text to use, whether it changed, and the bookkeeping."""

    text: str
    changed: bool
    stats: TokenStats
    changes: Changes = field(default_factory=Changes)

    @property
    def saved_pct(self) -> float:
        return self.stats.saved_pct


def measure(before: str, after: str, method: str = "auto") -> TokenStats:
    resolved = resolve_method(method)
    return TokenStats(
        before_tokens=count_tokens(before, resolved),
        after_tokens=count_tokens(after, resolved),
        before_chars=len(before),
        after_chars=len(after),
        method=resolved,
    )


def _trim_string(value: str, policy: Policy, changes: Changes) -> str:
    limit = policy.max_string_chars
    if limit and len(value) > limit:
        changes.strings_trimmed += 1
        return value[: max(limit - 1, 0)] + "…"
    return value


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def compress_value(
    value: Any,
    policy: Policy | None = None,
    *,
    _depth: int = 0,
    _changes: Changes | None = None,
    _in_array: bool = False,
) -> tuple[Any, Changes]:
    """Return a compressed copy of ``value`` and what was changed."""
    policy = policy or Policy()
    changes = _changes if _changes is not None else Changes()

    if isinstance(value, dict):
        if _depth >= policy.max_depth:
            changes.depth_cut += 1
            return f"<object: {len(value)} keys>", changes
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key in policy.drop_keys:
                changes.keys_dropped += 1
                continue
            if _in_array and policy.keep_keys and key not in policy.keep_keys:
                changes.keys_dropped += 1
                continue
            new_item, _ = compress_value(
                item, policy, _depth=_depth + 1, _changes=changes
            )
            if policy.drop_null and new_item is None:
                changes.empty_dropped += 1
                continue
            if policy.drop_empty and _is_empty(new_item):
                changes.empty_dropped += 1
                continue
            result[key] = new_item
        return result, changes

    if isinstance(value, list):
        if _depth >= policy.max_depth:
            changes.depth_cut += 1
            return f"<array: {len(value)} items>", changes
        limit = policy.max_items
        items = value if not limit else value[:limit]
        new_items = [
            compress_value(
                item, policy, _depth=_depth + 1, _changes=changes, _in_array=True
            )[0]
            for item in items
        ]
        if policy.drop_empty:
            kept = [item for item in new_items if not _is_empty(item)]
            changes.empty_dropped += len(new_items) - len(kept)
            new_items = kept
        dropped = len(value) - len(items)
        if dropped:
            changes.items_dropped += dropped
            new_items.append(OMITTED_TEMPLATE.format(count=dropped))
        return new_items, changes

    if isinstance(value, str):
        return _trim_string(value, policy, changes), changes

    return value, changes


def _dumps(value: Any, compact: bool) -> str:
    if compact:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(value, ensure_ascii=False, indent=2)


def compress_text(
    text: str,
    policy: Policy | None = None,
    *,
    method: str = "auto",
    force: bool = False,
) -> CompressionResult:
    """Compress a JSON document held as text.

    Non-JSON text (a plain ``"pong"``, an HTML error page, a binary blob) is returned
    unchanged. When the compressed form would not be smaller, the original is returned too
    unless ``force`` is set.
    """
    policy = policy or Policy()

    def stats_for(new_text: str) -> TokenStats:
        return measure(text, new_text, method)

    try:
        parsed = json.loads(text)
    except ValueError:
        return CompressionResult(text=text, changed=False, stats=stats_for(text))

    compressed, changes = compress_value(parsed, policy)
    new_text = _dumps(compressed, policy.compact)
    stats = stats_for(new_text)
    if not force and stats.after_tokens >= stats.before_tokens:
        return CompressionResult(
            text=text,
            changed=False,
            stats=measure(text, text, method),
            changes=Changes(),
        )
    return CompressionResult(text=new_text, changed=new_text != text, stats=stats, changes=changes)


def compress_json(
    value: Any,
    policy: Policy | None = None,
    *,
    method: str = "auto",
) -> tuple[Any, Changes, TokenStats]:
    """Compress an already-parsed value, measuring it as compact JSON."""
    policy = policy or Policy()
    before_text = _dumps(value, policy.compact)
    compressed, changes = compress_value(value, policy)
    after_text = _dumps(compressed, policy.compact)
    return compressed, changes, measure(before_text, after_text, method)


def summarise(results: list[CompressionResult]) -> dict[str, Any]:
    """Aggregate several messages into one report line's worth of numbers."""
    before = sum(item.stats.before_tokens for item in results)
    after = sum(item.stats.after_tokens for item in results)
    return {
        "messages": len(results),
        "before_tokens": before,
        "after_tokens": after,
        "saved_tokens": before - after,
        "saved_pct": round(100.0 * (before - after) / before, 1) if before else 0.0,
        "method": results[0].stats.method if results else resolve_method("auto"),
    }


def human_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"
