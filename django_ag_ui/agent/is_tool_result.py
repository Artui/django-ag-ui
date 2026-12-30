from __future__ import annotations

from typing import TypeGuard

from pydantic_ai.messages import (
    RetryPromptPart,  # ty: ignore[deprecated]
    ToolReturnPart,
)


def is_tool_result(part: object) -> TypeGuard[ToolReturnPart | RetryPromptPart]:  # ty: ignore[deprecated]
    """Whether ``part`` answers a tool call, as the adapter's cut counts one."""
    if isinstance(part, ToolReturnPart):
        return True
    return isinstance(part, RetryPromptPart) and part.tool_name is not None  # ty: ignore[deprecated]


__all__ = ["is_tool_result"]
