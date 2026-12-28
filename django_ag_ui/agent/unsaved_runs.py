from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace
from typing import Any

from ag_ui.core import AssistantMessage, Message, RunAgentInput, ToolMessage, UserMessage
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic_ai.messages import ModelMessage, ModelResponse, UserPromptPart
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.held_by import held_by
from django_ag_ui.agent.is_compacted import is_compacted
from django_ag_ui.agent.is_copied_prompt import is_copied_prompt
from django_ag_ui.agent.is_joined import is_joined
from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.logged_run import logged_run
from django_ag_ui.agent.logged_start import logged_start
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.thread_prompts_of import thread_prompts_of
from django_ag_ui.agent.types.noted_run import NotedRun
from django_ag_ui.agent.types.saved_run import SavedRun
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.agent.utils import is_queued_input
from django_ag_ui.agent.with_file_prompts import with_file_prompts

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
    thread = {prompt.id for prompt in thread_prompts_of(history) or []}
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
        snapshot = await _snapshot(steps, at, history, run_id) if compacted else ()
        listed = thread_prompts_of(snapshot) or []
        sent = tuple(prompt for prompt in listed if prompt.turn == listed[-1].turn)
        prompts = with_file_prompts(prompts, sent, snapshot)
        if compacted and thread:
            gone = [one.id for one in prompts[:-1] if one.id not in thread and _is_file(one)]
            prompts = tuple(one for one in prompts if one.id not in gone)
        same = prompts and all(said.get(prompt.id) == _text(prompt) for prompt in prompts)
        same = same and not _shows_other_files(kept, sent)
        run = _of_run(history, at)
        in_row = same and not _lacks_answer(run, kept) or _is_told(run, kept, compacted=compacted)
        may_have_lost_steps = compacted and not held_by(run, kept) & _STEPS
        reads_on = not in_row or may_have_lost_steps
        if reads_on and limit is not None:
            rest = await runs.read(at, request=request, after=entries[-1].seq)
            events += [entry.event for entry in rest]
        results = any(isinstance(message, ToolMessage) for message in started.messages)
        answers = results or bool(started.resume)
        logged = logged_run(UnsavedRun(at, prompts, answers=answers, sent=sent), events)
        if in_row:
            found[-1:] = [replace(run, went_on_from=tuple(snapshot)) for run in found[-1:]]
        if in_row and not _lacks_a_note(logged, kept, compacted=compacted and bool(found)):
            cut_by_a_prompt_asked_again = not (
                run or compacted or is_joined(prompts[-1], history, found)
            )
            if cut_by_a_prompt_asked_again:
                found.append(UnsavedRun(at, ()))
            elif same and at == run_id:
                found.append(SavedRun(at, prompts))
            break
        lost_its_answer = not any(isinstance(message, ModelResponse) for message in run)
        if in_row and lost_its_answer:
            found = [*map(_placed, found), replace(logged, prompts=())]
            break
        found.append(logged)
        record = await steps.get_run(run_id=at)
        at = None if record is None else record.parent_run_id
    return found[::-1]


async def _snapshot(
    steps: Any, at: str, history: Sequence[ModelMessage], resumed: str
) -> Sequence[ModelMessage]:
    """What the run ``at`` left, which ``history`` is where that is the ``resumed`` run."""
    if at == resumed:
        return history
    snapshot = await steps.latest_snapshot(run_id=at, include_interrupted=True)
    return () if snapshot is None else snapshot.messages


def _shows_other_files(row: Sequence[Message], sent: Sequence[ThreadPrompt]) -> bool:
    """Whether ``row`` holds a prompt of ``sent`` with files, and they are not those it had."""
    files = {prompt.id: prompt.files for prompt in sent}
    held = [ThreadPrompt.of(m) for m in row if isinstance(m, UserMessage) and m.id in files]
    return any(prompt.files and prompt.files != files[prompt.id] for prompt in held)


def _last_run(history: Sequence[ModelMessage]) -> Sequence[ModelMessage]:
    """The messages of the resumed run, which a request that no model answered does not name."""
    run_id = history[-1].run_id
    return history[-1:] if run_id is None else _of_run(history, run_id)


def _is_told(run: Sequence[ModelMessage], row: Sequence[Message], *, compacted: bool) -> bool:
    """Whether ``row`` holds the ``run`` as a history, ``compacted`` or not, tells it."""
    held = _told_by(run, row)
    if held & _STEPS:
        return True
    if "prompt" not in held:
        return bool(held) and not compacted
    if _lacks_answer(run, row):
        return False
    dumped = [m for m in OutcomeAGUIAdapter.dump_messages(run) if isinstance(m, UserMessage)]
    said = [said_prompts(message)[0] for message in dumped]
    stored = [one for message in row for one in said_prompts(message)]
    if any(not is_copied_prompt(one, held) for one in said for held in stored if one.id == held.id):
        return False
    joined_to_the_last = said[-2:-1]
    return any(is_copied_prompt(one, held) for one in joined_to_the_last or said for held in stored)


def _told_by(run: Sequence[ModelMessage], row: Sequence[Message]) -> set[str]:
    """What tells ``run`` in ``row``, less the results sent with its prompt: a failed run's."""
    sent = [part for m in run if get_ui_message_id(m) for part in m.parts]
    asked = any(isinstance(part, UserPromptPart) for part in sent)
    return held_by(run, row) - ({"result"} if asked else set())


def _lacks_a_note(run: UnsavedRun, row: Sequence[Message], *, compacted: bool) -> bool:
    """Whether ``row`` lacks a note of ``run``: a failed run saves its calls and leaves it out."""
    if not isinstance(run, NotedRun) or (_calls(run.steps) & _calls(row) and not compacted):
        return False
    held = {message.id for message in row}
    return any(note.id not in held for note in run.notes)


def _calls(messages: Iterable[Message]) -> set[str]:
    made = [m.tool_calls or () for m in messages if isinstance(m, AssistantMessage)]
    return {call.id for calls in made for call in calls}


def _placed(run: UnsavedRun) -> NotedRun:
    """``run`` as one with notes, so that those of a run before it are put ahead of it."""
    return run if isinstance(run, NotedRun) else NotedRun(**vars(run), steps=())


def _lacks_answer(run: Sequence[ModelMessage], row: Sequence[Message]) -> bool:
    """Whether ``run`` called a tool or answered, and its turn in ``row`` tells another run."""
    dumped = OutcomeAGUIAdapter.dump_messages(run)
    made = [message for message in dumped if isinstance(message, AssistantMessage)]
    turn = [m for m in _turn_of(run, row) if isinstance(m, AssistantMessage)]
    if (calls := _calls(made)) and not calls & _calls(turn):
        return True
    stored = {message.content for message in turn}
    return bool(made) and not any(m.content and m.content in stored for m in made)


def _turn_of(run: Sequence[ModelMessage], row: Sequence[Message]) -> Sequence[Message]:
    """What ``row`` holds from the last prompt of ``run`` to the next one, or all without one."""
    own = {get_ui_message_id(message) for message in run}
    asked = [
        at for at, m in enumerate(row) if isinstance(m, UserMessage) and not is_sent_by_tool(m)
    ]
    start = max((at for at in asked if row[at].id in own), default=None)
    if start is None:
        return row
    return row[start : next((at for at in asked if at > start), None)]


def _of_run(history: Sequence[ModelMessage], run_id: str) -> list[ModelMessage]:
    return [message for message in history if message.run_id == run_id]


def _text(prompt: UserMessage) -> str:
    return said_prompts(prompt)[0].text


def _is_file(prompt: UserMessage) -> bool:
    return isinstance(prompt.content, list) and not _text(prompt)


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
