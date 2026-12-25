from __future__ import annotations

from collections.abc import Collection
from itertools import dropwhile
from typing import Any


async def ran_since(steps: Any, thread_id: str, asked_by: str, calls: Collection[str]) -> set[str]:
    """The ``calls`` a later run recorded; ``asked_by``'s own row may be a tool that asked again."""
    runs = await steps.list_runs(conversation_id=thread_id)
    since = list(dropwhile(lambda run: run.run_id != asked_by, runs))[1:]
    return {
        call
        for run in since
        for call in calls
        if await steps.get_tool_effect(run_id=run.run_id, tool_call_id=call) is not None
    }


__all__ = ["ran_since"]
