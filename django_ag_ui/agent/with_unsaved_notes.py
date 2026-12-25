from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace

from ag_ui.core import ActivityMessage, AssistantMessage, Message, ToolMessage
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, UserPromptPart
from pydantic_ai.ui._utils import get_ui_message_id, set_ui_message_id

from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.agent.types.noted_run import NotedRun


def with_unsaved_notes(
    history: Sequence[ModelMessage], runs: Sequence[NotedRun], row: Sequence[Message]
) -> list[ModelMessage]:
    """``history``, with what tools enqueued in ``runs`` where it was sent, unless in ``row``."""
    held = {message.id for message in row}
    out = list(history)
    for index, run in enumerate(runs):
        own = {prompt.id for prompt in run.prompts}
        asked_again = own and not any(_is_of(message, [run]) for message in out)
        lost = {note.id: note for note in run.notes if note.id not in held}
        if asked_again:
            continue
        out = [one for message in _without_copies(out, run, lost) for one in _apart(message, run)]
        asked = [at for at, message in enumerate(out) if get_ui_message_id(message) in own]
        begun = (at for at, message in enumerate(out) if _is_of(message, runs[index:]))
        start = asked[-1] + 1 if asked else next(begun, len(out))
        sent = _sent(out, run, lost, start)
        out = [one for at in range(len(out) + 1) for one in [*sent.get(at, ()), *out[at : at + 1]]]
    return out


def _is_of(message: ModelMessage, runs: Iterable[NotedRun]) -> bool:
    """Whether one of ``runs`` made ``message``, or was posted it: a joined prompt has no run."""
    name = get_ui_message_id(message)
    return any(
        message.run_id == run.run_id or any(name == prompt.id for prompt in run.prompts)
        for run in runs
    )


def _without_copies(
    history: Sequence[ModelMessage], run: NotedRun, lost: Mapping[str, ActivityMessage]
) -> list[ModelMessage]:
    texts = [one.text for note in lost.values() for one in said_prompts(note)]
    out: list[ModelMessage] = []
    for message in history:
        # A snapshot from before the mark, or a host's own, has a note as a prompt with no id.
        unmarked = message.run_id in (run.run_id, None) and get_ui_message_id(message) is None
        parts = [
            part
            for name, group in enqueued_parts(message)
            for part in group
            if name not in lost
            and not (
                unmarked
                and name is None
                and isinstance(part, UserPromptPart)
                and part.content in texts
            )
        ]
        if len(parts) == len(message.parts):
            out.append(message)
        elif parts:
            metadata = dict(message.metadata or {})
            mark = metadata.pop(Delivery.KEY, {})
            metadata[Delivery.KEY] = {name: mark[name] for name in mark if name not in lost}
            out.append(replace(message, parts=parts, metadata=metadata))
    return out


def _apart(message: ModelMessage, run: NotedRun) -> list[ModelMessage]:
    """``message``, after the results of ``run`` that the prompt of the next run was joined to."""
    if message.run_id == run.run_id or isinstance(message, ModelResponse):
        return [message]
    ran = {step.tool_call_id for step in run.steps if isinstance(step, ToolMessage)}
    own = [part for part in message.parts if getattr(part, "tool_call_id", None) in ran]
    rest = [part for part in message.parts if part not in own]
    if not own:
        return [message]
    after = [replace(message, parts=rest)] if rest else []
    return [ModelRequest(parts=own, run_id=run.run_id), *after]


def _sent(
    history: Sequence[ModelMessage], run: NotedRun, lost: Collection[str], start: int
) -> dict[int, list[ModelMessage]]:
    places: dict[int, int] = {}
    known = [_names([step]) for step in run.steps]
    end = len(known)
    for at in range(len(history) - 1, -1, -1):
        # A request that no model answered names no run.
        if history[at].run_id in (run.run_id, None):
            names = _names(OutcomeAGUIAdapter.dump_messages([history[at]]))
            told = [step for step in range(end) if names & known[step]]
            end = places[at] = told[-1] if told else end
    sent: dict[int, list[ModelMessage]] = {}
    for step, note in enumerate(run.steps):
        if note.id in lost:
            before = [at + 1 for at, held in places.items() if held < step]
            sent.setdefault(max(before, default=start), []).append(_marked(note.id, run.run_id))
    return sent


def _names(messages: Iterable[Message]) -> set[tuple[str, str]]:
    """What tells a message of a run in its log: its calls, the call it answers or its text."""
    names: set[tuple[str, str]] = set()
    for message in messages:
        if isinstance(message, ToolMessage):
            names.add(("result", message.tool_call_id))
        elif isinstance(message, AssistantMessage):
            names |= {("call", call.id) for call in message.tool_calls or ()}
            names |= {("text", message.content)} if message.content else set()
    return names


def _marked(note_id: str, run_id: str) -> ModelRequest:
    mark = {Delivery.KEY: {note_id: None}}
    request = ModelRequest(parts=[UserPromptPart(note_id)], run_id=run_id, metadata=mark)
    set_ui_message_id(request, note_id)
    return request


__all__ = ["with_unsaved_notes"]
