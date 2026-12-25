from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import Message, RunAgentInput, UserMessage
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.held_by import held_by
from django_ag_ui.agent.is_compacted import is_compacted
from django_ag_ui.agent.logged_start import logged_start
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.agent.utils import is_queued_input

_IDS = frozenset({"prompt", "call", "result"})
_ENDS = frozenset({"RUN_FINISHED", "RUN_ERROR"})
# A queued start keeps the posted input ahead of the run's own first event.
_TO_ITS_START = 2


async def unsaved_runs(
    runs: RunStore,
    steps: Any,
    run_id: str,
    *,
    history: Sequence[ModelMessage],
    row: Sequence[Message] | None,
    thread_id: str,
    request: HttpRequest,
) -> list[UnsavedRun]:
    last = [message for message in history if message.run_id == history[-1].run_id]
    if not is_compacted(history) or held_by(last, row or ()) & _IDS:
        return []
    stored = {message.id for message in row or ()}
    found: list[UnsavedRun] = []
    at: str | None = run_id
    while at is not None and all(at != run.run_id for run in found):
        limit = None if row is None else _TO_ITS_START
        events = [entry.event for entry in await runs.read(at, request=request, limit=limit)]
        started = logged_start(events)
        if started is None or started.thread_id != thread_id:
            break
        # Such a run was saved in a row that is since deleted, and stays deleted.
        if row is None and any(event["type"] in _ENDS for event in events):
            break
        prompts = _posted_prompts(events[0], started)
        lacked = tuple(prompt for prompt in prompts if prompt.id not in stored)
        if prompts and not lacked:
            break
        found.append(UnsavedRun(at, lacked))
        record = await steps.get_run(run_id=at)
        at = None if record is None else record.parent_run_id
    return _each_prompt_once(found[::-1])


def _each_prompt_once(runs: list[UnsavedRun]) -> list[UnsavedRun]:
    """``runs``, oldest first, each prompt left to the first of them that posted it."""
    claimed: set[str] = set()
    out: list[UnsavedRun] = []
    for run in runs:
        own = tuple(prompt for prompt in run.prompts if prompt.id not in claimed)
        claimed.update(prompt.id for prompt in own)
        out.append(UnsavedRun(run.run_id, own))
    return out


def _posted_prompts(first: dict[str, Any], started: RunAgentInput) -> tuple[UserMessage, ...]:
    """The prompts of the run's new turn, with their inline files where a queue kept the input."""
    whole: list[Message] = []
    if is_queued_input(first) and "input" in first["value"]:
        posted = RunAgentInput.model_validate(first["value"]["input"])
        whole = continued_history([], posted.messages)[1]
    known = {message.id for message in whole}
    turn = [*whole, *(message for message in started.messages if message.id not in known)]
    return tuple(message for message in turn if isinstance(message, UserMessage))


__all__ = ["unsaved_runs"]
