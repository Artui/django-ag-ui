from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import AssistantMessage, Message, ToolMessage


def with_stopped_results(
    posted: Sequence[Message], results: Sequence[ToolMessage]
) -> list[Message]:
    """``posted`` and the stored ``results`` it lacks, where its new turn begins."""
    at = max((at for at, m in enumerate(posted, 1) if isinstance(m, AssistantMessage)), default=0)
    told = {m.tool_call_id for m in posted if isinstance(m, ToolMessage)}
    return [*posted[:at], *(m for m in results if m.tool_call_id not in told), *posted[at:]]


__all__ = ["with_stopped_results"]
