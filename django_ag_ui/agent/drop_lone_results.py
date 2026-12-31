from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai.messages import ModelMessage, ModelRequest, ToolCallPart

from django_ag_ui.agent.is_tool_result import is_tool_result


def drop_lone_results(messages: Sequence[ModelMessage]) -> None:
    """Take out each result whose call a compaction dropped: such a history is never resumed."""
    made: set[str] = set()
    for message in messages:
        if not isinstance(message, ModelRequest):
            made |= {part.tool_call_id for part in message.parts if isinstance(part, ToolCallPart)}
            continue
        parts = [p for p in message.parts if not is_tool_result(p) or p.tool_call_id in made]
        if parts and len(parts) < len(message.parts):
            message.parts = parts


__all__ = ["drop_lone_results"]
