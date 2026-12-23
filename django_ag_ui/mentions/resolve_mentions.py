from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType

from django.http import HttpRequest

from django_ag_ui.agent.types.untrusted_context_item import UntrustedContextItem
from django_ag_ui.constants import MAX_MENTION_TEXT_CHARS, MENTION_NOT_RESOLVED
from django_ag_ui.mentions.resolve_from_source import resolve_from_source
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource

_LABEL = "What the user mentioned in this conversation"
_MAX_CLIENT_CHARS = 120
_WHITESPACE_RUN = re.compile(r"\s+")


async def resolve_mentions(
    refs: Sequence[MentionRef],
    sources: Sequence[MentionSource],
    request: HttpRequest,
    *,
    known: Mapping[MentionRef, str] = MappingProxyType({}),
) -> UntrustedContextItem:
    """What the run's agent is told of ``refs``: the ``known`` texts, and each source's own."""
    texts = dict(known)
    for source in sources:
        texts |= await resolve_from_source(source, refs, request)
    lines = [_line(ref, texts.get(ref)) for ref in refs]
    return UntrustedContextItem(label=_LABEL, value="\n".join(lines))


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
