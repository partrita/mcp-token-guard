"""Token counting that works offline.

Two methods:

* ``heuristic`` (default) — a dependency-free estimate: CJK characters count one token each,
  Latin/digit runs count ``ceil(len / 4)``, punctuation and symbols count one. It tracks real
  tokenizers within a few percent on JSON, and it is honest about being an estimate.
* ``tiktoken`` — exact counts for OpenAI's encodings, used only when the optional
  ``tiktoken`` extra is installed.
"""

from __future__ import annotations

import re
from functools import lru_cache

METHODS = ("auto", "heuristic", "tiktoken")
_CJK = re.compile(
    r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff00-\uffef]"
)
_PIECE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")


def heuristic_tokens(text: str) -> int:
    """Estimate BPE tokens without a tokenizer."""
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    rest = _CJK.sub(" ", text)
    total = cjk
    for match in _PIECE.finditer(rest):
        piece = match.group(0)
        if piece[0].isalnum():
            total += max(1, (len(piece) + 3) // 4)
        else:
            total += 1
    return total


@lru_cache(maxsize=1)
def _tiktoken_encoding():
    import tiktoken

    return tiktoken.get_encoding("cl100k_base")


def tiktoken_tokens(text: str) -> int:
    """Exact cl100k_base token count. Requires the ``tiktoken`` extra."""
    try:
        encoding = _tiktoken_encoding()
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise RuntimeError(
            "tiktoken is not installed. Use the heuristic method, or "
            "install the extra: pip install 'mcp-token-guard[tiktoken]'."
        ) from exc
    return len(encoding.encode(text, disallowed_special=()))


def resolve_method(method: str = "auto") -> str:
    """Return the method that will actually be used."""
    if method not in METHODS:
        raise ValueError(f"Unknown token method {method!r}; use one of {', '.join(METHODS)}.")
    if method != "auto":
        return method
    try:
        _tiktoken_encoding()
    except (ImportError, RuntimeError):
        return "heuristic"
    return "tiktoken"


def count_tokens(text: str, method: str = "auto") -> int:
    resolved = resolve_method(method)
    if resolved == "tiktoken":
        return tiktoken_tokens(text)
    return heuristic_tokens(text)
