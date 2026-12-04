"""Compression engine behaviour: what is kept, what is cut, and what the numbers say."""

from __future__ import annotations

import json

import pytest

from mcp_token_guard import Policy, compress_json, compress_text, measure
from mcp_token_guard.compress import Changes, TokenStats

PAYLOAD = {
    "query": "antibody",
    "count": 2,
    "results": [
        {
            "id": "PPR1",
            "title": "A paper",
            "abstract": "A" * 900,
            "doi": None,
            "note": "",
            "authors": ["Kim T", "Lee J"],
            "links": {"pdf": "https://example.org/1.pdf", "html": None},
        },
        {
            "id": "PPR2",
            "title": "Another paper",
            "abstract": "",
            "tags": [],
            "authors": [],
        },
    ],
    "debug": {"trace": "z" * 5000},
    "empty_list": [],
    "empty_object": {},
    "nothing": None,
}


def test_nulls_and_empties_are_dropped() -> None:
    compressed, changes, _ = compress_json({**PAYLOAD, "results": []}, Policy())
    assert "nothing" not in compressed
    assert "empty_list" not in compressed
    assert "empty_object" not in compressed
    assert changes.empty_dropped >= 3


def test_keep_null_keeps_everything() -> None:
    policy = Policy(drop_null=False, drop_empty=False, max_string_chars=0)
    compressed, _, _ = compress_json(PAYLOAD, policy)
    assert compressed["nothing"] is None
    assert compressed["empty_list"] == []


def test_long_strings_are_trimmed_with_a_marker() -> None:
    compressed, changes, _ = compress_json(PAYLOAD, Policy(max_string_chars=100))
    abstract = compressed["results"][0]["abstract"]
    assert len(abstract) == 100
    assert abstract.endswith("…")
    assert compressed["debug"]["trace"].endswith("…")
    assert changes.strings_trimmed == 2  # the abstract and the debug trace


def test_zero_max_string_chars_disables_trimming() -> None:
    compressed, changes, _ = compress_json(PAYLOAD, Policy(max_string_chars=0))
    assert len(compressed["results"][0]["abstract"]) == 900
    assert changes.strings_trimmed == 0


def test_lists_are_capped_with_a_marker() -> None:
    payload = {"items": list(range(50))}
    compressed, changes, _ = compress_json(payload, Policy(max_items=10))
    assert compressed["items"][:10] == list(range(10))
    assert compressed["items"][10] == "... +40 more"
    assert changes.items_dropped == 40


def test_drop_keys_removes_them_anywhere() -> None:
    compressed, changes, _ = compress_json(PAYLOAD, Policy(drop_keys=frozenset({"debug"})))
    assert "debug" not in compressed
    assert changes.keys_dropped == 1


def test_keep_keys_is_a_whitelist() -> None:
    compressed, _, _ = compress_json(
        {"query": "x", "count": 1, "results": [{"id": "1", "title": "t", "junk": "j"}]},
        Policy(keep_keys=frozenset({"id", "title"})),
    )
    assert compressed == {
        "query": "x",
        "count": 1,
        "results": [{"id": "1", "title": "t"}],
    }


def test_drop_and_keep_together_is_rejected() -> None:
    with pytest.raises(ValueError):
        Policy(drop_keys=frozenset({"a"}), keep_keys=frozenset({"b"}))


@pytest.mark.parametrize("kwargs", [{"max_string_chars": -1}, {"max_items": -1}, {"max_depth": 0}])
def test_invalid_policy(kwargs) -> None:
    with pytest.raises(ValueError):
        Policy(**kwargs)


def test_depth_limit_replaces_deep_containers() -> None:
    payload = {"a": {"b": {"c": {"d": 1}}}}
    compressed, changes, _ = compress_json(payload, Policy(max_depth=2))
    assert compressed["a"]["b"] == "<object: 1 keys>"
    assert changes.depth_cut == 1


def test_compact_output_is_smaller_than_pretty_output() -> None:
    pretty = json.dumps(PAYLOAD, indent=2)
    policy = Policy(max_string_chars=100, max_items=5)
    result = compress_text(pretty, policy)
    assert result.changed
    assert result.stats.after_tokens < result.stats.before_tokens
    assert result.saved_pct > 40
    assert "\n" not in result.text


def test_non_json_is_returned_untouched() -> None:
    result = compress_text("pong", Policy())
    assert result.text == "pong"
    assert not result.changed
    assert result.stats.saved_tokens == 0


def test_json_that_cannot_shrink_is_left_alone() -> None:
    result = compress_text("5", Policy())
    assert result.text == "5"
    assert not result.changed


def test_stats_math() -> None:
    stats = measure('{"a": 1}', '{"a":1}')
    assert stats.before_tokens >= stats.after_tokens
    assert stats.saved_tokens == stats.before_tokens - stats.after_tokens
    assert TokenStats(100, 25, 400, 100, "heuristic").saved_pct == 75.0
    assert TokenStats(0, 0, 0, 0, "heuristic").saved_pct == 0.0


def test_report_dict_has_the_documented_keys() -> None:
    stats = measure("a" * 400, "a" * 40)
    body = stats.as_dict()
    assert set(body) == {
        "before_tokens",
        "after_tokens",
        "saved_tokens",
        "saved_pct",
        "ratio",
        "before_chars",
        "after_chars",
        "token_method",
    }
    assert body["before_chars"] == 400
    assert body["after_chars"] == 40


def test_changes_touched_flag() -> None:
    assert not Changes().touched
    assert Changes(strings_trimmed=1).touched


def test_real_sample_saves_meaningfully() -> None:
    from mcp_token_guard.cli import sample_payload

    text = json.dumps(sample_payload(), ensure_ascii=False, indent=2)
    result = compress_text(text, Policy())
    assert result.stats.before_tokens > 1000
    assert result.saved_pct > 25
