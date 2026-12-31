from __future__ import annotations

from itertools import dropwhile
from typing import Any

from pydantic_ai.messages import ModelResponse


async def replied_since(steps: Any, thread_id: str, asked_by: str) -> bool:
    """Whether the model replied in a run after ``asked_by``; one that only read it did not."""
    runs = await steps.list_runs(conversation_id=thread_id)
    for run in list(dropwhile(lambda run: run.run_id != asked_by, runs))[1:]:
        snapshot = await steps.latest_snapshot(run_id=run.run_id, include_interrupted=True)
        messages = [] if snapshot is None else snapshot.messages
        if any(isinstance(m, ModelResponse) and m.run_id == run.run_id for m in messages):
            return True
    return False


__all__ = ["replied_since"]
