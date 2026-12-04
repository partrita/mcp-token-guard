"""Token counting: sane bounds, CJK handling, and method resolution."""

from __future__ import annotations

import pytest

from mcp_token_guard import count_tokens, heuristic_tokens, resolve_method
from mcp_token_guard.tokens import METHODS


def test_empty_text_is_zero() -> None:
    assert heuristic_tokens("") == 0


def test_counts_grow_with_text() -> None:
    short = heuristic_tokens('{"a": 1}')
    long = heuristic_tokens('{"a": 1, "b": [1, 2, 3, 4, 5]}')
    assert 0 < short < long


def test_ascii_ratio_is_near_four_chars_per_token() -> None:
    text = "the quick brown fox jumps over the lazy dog " * 20
    tokens = heuristic_tokens(text)
    chars_per_token = len(text) / tokens
    assert 3.0 < chars_per_token < 5.0


def test_cjk_costs_more_per_character() -> None:
    ascii_text = "a" * 60
    hangul_text = "항" * 60
    assert heuristic_tokens(hangul_text) > heuristic_tokens(ascii_text)


def test_punctuation_counts() -> None:
    assert heuristic_tokens("{}{}") == 4
    assert heuristic_tokens("   ") == 0  # whitespace is free


def test_resolve_auto_picks_a_real_method() -> None:
    assert resolve_method("auto") in {"heuristic", "tiktoken"}


def test_unknown_method_is_rejected() -> None:
    with pytest.raises(ValueError):
        resolve_method("gpt2")


def test_count_tokens_honours_the_method() -> None:
    assert count_tokens("hello world", "heuristic") == heuristic_tokens("hello world")


def test_tiktoken_method_explains_how_to_install_it() -> None:
    try:
        import tiktoken  # noqa: F401
    except ImportError:
        with pytest.raises(RuntimeError, match="tiktoken"):
            count_tokens("hello", "tiktoken")
    else:  # pragma: no cover - only when the extra is installed
        assert count_tokens("hello", "tiktoken") >= 1


def test_methods_tuple_is_the_public_list() -> None:
    assert METHODS == ("auto", "heuristic", "tiktoken")
