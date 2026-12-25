from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from django_spec_agents.persistence.types.run_waiting import RunWaiting
from pydantic_ai.messages import ModelMessage, ModelResponse

from django_ag_ui.agent.utils import WAITING_MARK


def mark_waiting(
    messages: Sequence[ModelMessage], waiting: Sequence[RunWaiting]
) -> list[ModelMessage]:
    """``messages``, whose last response then names the calls the run parked on, and why."""
    marked = list(messages)
    at = max(i for i, message in enumerate(marked) if isinstance(message, ModelResponse))
    mark = {WAITING_MARK: {call.tool_call_id: call.kind for call in waiting}}
    marked[at] = replace(marked[at], metadata={**(marked[at].metadata or {}), **mark})
    return marked


__all__ = ["mark_waiting"]
