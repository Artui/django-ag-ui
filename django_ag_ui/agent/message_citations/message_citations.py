from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic import TypeAdapter
from pydantic_ai.messages import Citation

_CITATION = TypeAdapter(Citation)


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def message_citations(content: str, at: int, citations: Sequence[Citation]) -> list[dict[str, Any]]:
    """``citations`` of a part whose text starts at code point ``at`` of ``content``."""
    out: list[dict[str, Any]] = []
    for citation in citations:
        dumped = _CITATION.dump_python(citation, mode="json")
        if citation.anchor is not None:
            dumped["anchor"]["start"] = _utf16(content[: at + citation.anchor.start])
            dumped["anchor"]["end"] = _utf16(content[: at + citation.anchor.end])
        out.append(dumped)
    return out


__all__ = ["message_citations"]
