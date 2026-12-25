from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from ag_ui.core import AssistantMessage, Message, RunAgentInput, UserMessage
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic_ai.messages import ModelMessage, ModelRequest

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.held_by import held_by
from django_ag_ui.agent.is_compacted import is_compacted
from django_ag_ui.agent.is_copied_prompt import is_copied_prompt
from django_ag_ui.agent.logged_run import logged_run
from django_ag_ui.agent.logged_start import logged_start
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.types.saved_run import SavedRun
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.agent.utils import is_queued_input

_STEPS = frozenset({"call", "result"})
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
    kept, compacted = row or (), is_compacted(history)
    if _is_told(_last_run(history), kept, compacted=compacted):
        return []
    said = {m.id: _text(m) for m in kept if isinstance(m, UserMessage)}
    found: list[UnsavedRun] = []
    at: str | None = run_id
    while at is not None and all(at != run.run_id for run in found):
        limit = None if row is None else _TO_ITS_START
        entries = await runs.read(at, request=request, limit=limit)
        events = [entry.event for entry in entries]
        started = logged_start(events)
        if started is None or started.thread_id != thread_id:
            break
        # Such a run was saved in a row that is since deleted, and stays deleted.
        if row is None and any(event["type"] in _ENDS for event in events):
            break
        prompts = _posted_prompts(events[0], started)
        same = prompts and all(said.get(prompt.id) == _text(prompt) for prompt in prompts)
        run = _of_run(history, at)
        if same and not _lacks_answer(run, kept) or _is_told(run, kept, compacted=compacted):
            cut_by_a_prompt_asked_again = not (
                run or compacted or _is_joined(prompts[-1], history, found)
            )
            if cut_by_a_prompt_asked_again:
                found.append(UnsavedRun(at, ()))
            elif same and at == run_id:
                found.append(SavedRun(at, prompts))
            break
        if limit is not None:
            rest = await runs.read(at, request=request, after=entries[-1].seq)
            events += [entry.event for entry in rest]
        found.append(logged_run(UnsavedRun(at, prompts), events))
        record = await steps.get_run(run_id=at)
        at = None if record is None else record.parent_run_id
    return found[::-1]


def _last_run(history: Sequence[ModelMessage]) -> Sequence[ModelMessage]:
    """The messages of the resumed run, which a request that no model answered does not name."""
    run_id = history[-1].run_id
    return history[-1:] if run_id is None else _of_run(history, run_id)


def _is_told(run: Sequence[ModelMessage], row: Sequence[Message], *, compacted: bool) -> bool:
    """Whether ``row`` holds the ``run`` as a history, ``compacted`` or not, tells it."""
    held = held_by(run, row)
    if held & _STEPS:
        return True
    if "prompt" not in held:
        return bool(held) and not compacted
    if _lacks_answer(run, row):
        return False
    asked = [_without_added(message) for message in run]
    dumped = [m for m in OutcomeAGUIAdapter.dump_messages(asked) if isinstance(m, UserMessage)]
    said = [said_prompts(message)[0] for message in dumped]
    stored = [one for message in row for one in said_prompts(message)]
    if any(not is_copied_prompt(one, held) for one in said for held in stored if one.id == held.id):
        return False
    joined_to_the_last = said[-2:-1]
    return any(is_copied_prompt(one, held) for one in joined_to_the_last or said for held in stored)


def _without_added(message: ModelMessage) -> ModelMessage:
    """``message`` less the prompts the server added to it, which go by the id of a posted one."""
    if not isinstance(message, ModelRequest):
        return message
    added = {id(part) for part, prompt in client_prompts_of(message) if prompt is None}
    return replace(message, parts=[part for part in message.parts if id(part) not in added])


def _lacks_answer(run: Sequence[ModelMessage], row: Sequence[Message]) -> bool:
    """Whether ``run`` called a tool or answered, and ``row`` holds no text it answered."""
    dumped = OutcomeAGUIAdapter.dump_messages(run)
    texts = [message.content for message in dumped if isinstance(message, AssistantMessage)]
    stored = {message.content for message in row if isinstance(message, AssistantMessage)}
    told = any(text and text in stored for text in texts)
    return bool(texts) and not told


def _is_joined(
    prompt: UserMessage, history: Sequence[ModelMessage], later: Sequence[UnsavedRun]
) -> bool:
    """Whether the first request of the ``later`` runs holds ``prompt`` ahead of their own."""
    ids = {run.run_id for run in later}
    first = next((message for message in history if message.run_id in ids), None)
    if first is None:
        return False
    dumped = [m for m in OutcomeAGUIAdapter.dump_messages([first]) if isinstance(m, UserMessage)]
    own = Counter(_text(one) for run in later for one in run.prompts)
    return _text(prompt) in Counter(_text(one) for one in dumped) - own


def _of_run(history: Sequence[ModelMessage], run_id: str) -> list[ModelMessage]:
    return [message for message in history if message.run_id == run_id]


def _text(prompt: UserMessage) -> str:
    return said_prompts(prompt)[0].text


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
