from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from contextlib import suppress
from typing import Any, cast

from django.http import HttpRequest

from django_ag_ui.mentions.ask_source import ask_source
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource

_logger = logging.getLogger("django_ag_ui.mentions")


async def resolve_from_source(
    source: MentionSource, refs: Sequence[MentionRef], request: HttpRequest
) -> dict[MentionRef, str]:
    """The text of each of ``source``'s own ``refs`` that resolved, asked alone if a batch fails."""
    own = tuple(ref for ref in refs if ref.kind in source.kinds)
    if not own:
        return {}
    task = cast("asyncio.Task[Any]", asyncio.current_task())
    cancels = task.cancelling()

    async def ask(asked: tuple[MentionRef, ...]) -> dict[MentionRef, str]:
        def texts(answer: Any) -> dict[MentionRef, str]:
            found = {ref: answer.get((ref.kind, ref.id)) for ref in asked}
            return {
                ref: text for ref, text in found.items() if isinstance(text, str) and text.strip()
            }

        return await ask_source(source.resolve, request, asked, read=texts)

    def end_if_cancelled() -> None:
        """A ``resolve`` may answer a cancel, or raise its own error in its place."""
        if task.cancelling() > cancels:
            raise asyncio.CancelledError

    try:
        return await ask(own)
    except Exception:
        end_if_cancelled()
        _logger.exception("django-ag-ui: the mention source %r failed to resolve", source.name)
    found: dict[MentionRef, str] = {}
    for ref in own if len(own) > 1 else ():
        with suppress(Exception):
            found |= await ask((ref,))
        end_if_cancelled()
    return found


__all__ = ["resolve_from_source"]
