from __future__ import annotations

from collections.abc import Iterable, Sequence

from pydantic_ai.messages import ToolCallPart

from django_ag_ui.agent.unheld_approvals import unheld_approvals


def as_last_held(
    posted: Iterable[ToolCallPart], held: Sequence[ToolCallPart]
) -> list[ToolCallPart]:
    """``posted``, with a call sent as it was held before an edit put as ``held`` has it last."""
    last = {call.tool_call_id: call for call in held}
    return [
        last[call.tool_call_id]
        if any(_same(call, asked) for asked in held) and not _same(call, last[call.tool_call_id])
        else call
        for call in posted
    ]


def _same(call: ToolCallPart, other: ToolCallPart) -> bool:
    return not unheld_approvals([call.tool_call_id], [call], [other])


__all__ = ["as_last_held"]
