from __future__ import annotations

from collections.abc import Collection
from typing import Any

from pydantic_ai.messages import ModelResponse
from pydantic_ai.ui._adapter import pending_tool_calls

from django_ag_ui.agent.utils import WAITING_MARK


async def answers_its_page_calls(steps: Any, run_id: str, answered: Collection[str]) -> bool:
    """Whether ``run_id`` parked with only page tools' calls open, and ``answered`` has each."""
    snapshot = await steps.latest_snapshot(run_id=run_id, include_interrupted=True)
    history = [] if snapshot is None else snapshot.messages
    last = next((m for m in reversed(history) if isinstance(m, ModelResponse)), None)
    waits = {} if last is None else (last.metadata or {}).get(WAITING_MARK) or {}
    open_calls = {call.tool_call_id for call in pending_tool_calls(history)}
    kinds = {waits.get(call) for call in open_calls}
    return kinds == {"external"} and open_calls <= {*answered}


__all__ = ["answers_its_page_calls"]
