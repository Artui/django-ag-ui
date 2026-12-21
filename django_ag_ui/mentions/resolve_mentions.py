from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from typing import Any

from django.http import HttpRequest

from django_ag_ui.agent.types.untrusted_context_item import UntrustedContextItem
from django_ag_ui.constants import MAX_MENTION_TEXT_CHARS, MENTION_NOT_RESOLVED
from django_ag_ui.mentions.ask_source import ask_source
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource

_LABEL = "What the user mentioned in this conversation"
_MAX_CLIENT_CHARS = 120
_WHITESPACE_RUN = re.compile(r"\s+")

_logger = logging.getLogger("django_ag_ui.mentions")


async def resolve_mentions(
    refs: Sequence[MentionRef], sources: Sequence[MentionSource], request: HttpRequest
) -> UntrustedContextItem:
    """What the run's agent is told of ``refs``, each source asked once for its own."""
    texts: dict[MentionRef, str] = {}
    for source in sources:
        own = tuple(ref for ref in refs if ref.kind in source.kinds)
        if own:
            texts |= await _resolved(source, own, request)
    lines = [_line(ref, texts.get(ref)) for ref in refs]
    return UntrustedContextItem(label=_LABEL, value="\n".join(lines))


async def _resolved(
    source: MentionSource, refs: Sequence[MentionRef], request: HttpRequest
) -> dict[MentionRef, str]:
    """The text of each of ``refs`` that resolved; none of them when ``resolve`` fails."""

    def texts(answer: Any) -> dict[MentionRef, str]:
        found = {ref: answer.get((ref.kind, ref.id)) for ref in refs}
        return {ref: text for ref, text in found.items() if isinstance(text, str) and text.strip()}

    try:
        return await ask_source(source.resolve, request, refs, read=texts)
    except Exception:
        _logger.exception("django-ag-ui: the mention source %r failed to resolve", source.name)
        return {}


def _line(ref: MentionRef, text: str | None) -> str:
    """One mention on its own line; a refusal leads, so a cut line never shows words alone."""
    said = _one_line(ref.text, _MAX_CLIENT_CHARS)
    if text is None:
        return f"- {MENTION_NOT_RESOLVED}: {said}"
    told = _one_line(text, MAX_MENTION_TEXT_CHARS)
    return f"- {said} (kind: {ref.kind}, id: {_one_line(ref.id, _MAX_CLIENT_CHARS)}): {told}"


def _one_line(text: str, limit: int) -> str:
    """``text`` with its whitespace collapsed, cut to ``limit`` characters."""
    line = _WHITESPACE_RUN.sub(" ", text).strip()
    return line if len(line) <= limit else f"{line[: limit - 3]}..."


__all__ = ["resolve_mentions"]
