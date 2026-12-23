from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from django.http import HttpRequest

from django_ag_ui.mentions.ask_source import ask_source
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource

_logger = logging.getLogger("django_ag_ui.mentions")


async def resolve_from_source(
    source: MentionSource, refs: Sequence[MentionRef], request: HttpRequest
) -> dict[MentionRef, str]:
    """The text of each of ``source``'s own ``refs`` that resolved; none when ``resolve`` fails."""
    own = tuple(ref for ref in refs if ref.kind in source.kinds)
    if not own:
        return {}

    def texts(answer: Any) -> dict[MentionRef, str]:
        found = {ref: answer.get((ref.kind, ref.id)) for ref in own}
        return {ref: text for ref, text in found.items() if isinstance(text, str) and text.strip()}

    try:
        return await ask_source(source.resolve, request, own, read=texts)
    except Exception:
        _logger.exception("django-ag-ui: the mention source %r failed to resolve", source.name)
        return {}


__all__ = ["resolve_from_source"]
