from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import replace

from ag_ui.core import ActivityMessage, AssistantMessage, Message, ToolMessage, UserMessage
from pydantic_ai.messages import ModelMessage, ModelRequest
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.is_compacted import is_compacted
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.types.client_prompt import ClientPrompt


def with_logged_steps(
    history: Sequence[ModelMessage],
    thread: Sequence[Message],
    *,
    last: Sequence[Message] = (),
    run_id: str,
) -> list[ModelMessage]:
    """``history`` with the steps ``thread`` and ``last`` hold and its snapshot never got."""
    calls = {
        call.id: AssistantMessage(id="", role="assistant", tool_calls=[call])
        for message in [*thread, *last]
        if isinstance(message, AssistantMessage)
        for call in message.tool_calls or ()
    }
    whole = [*history, *_loaded(last, calls, run_id)]
    if is_compacted(history):
        return whole
    held = {name for message in whole for name in _names(message)}
    answered = {
        m.tool_call_id
        for m in thread
        if isinstance(m, ToolMessage)
        and m.tool_call_id in calls
        and held.isdisjoint((f"call {m.tool_call_id}", f"result {m.tool_call_id}"))
    }
    after: str | None = None
    for message in thread:
        names = _told(message)
        if isinstance(message, UserMessage) or held.intersection(names):
            after = next((name for name in names if name in held), after)
            continue
        lost = [name for name in names if name.partition(" ")[2] in answered]
        if after is None or not lost or len(lost) < len(names):
            continue
        at = max(at for at, one in enumerate(whole, 1) if after in _names(one))
        whole[at - 1 : at] = parts = _ahead_of_its_prompts(whole[at - 1])
        at += len(parts) > 1 and after not in _names(parts[0])
        whole[at:at] = _loaded([message], calls, whole[at - 1].run_id)
        held.update(names)
        after = names[-1]
    return whole


def _ahead_of_its_prompts(message: ModelMessage) -> list[ModelMessage]:
    """``message`` as the results it opens with, then the prompts a client posted with them."""
    sent = [part for part, held in client_prompts_of(message) if held is not None and held.id]
    at = next((at for at, part in enumerate(message.parts) if sent and part is sent[0]), 0)
    if not isinstance(message, ModelRequest) or not at:
        return [message]
    drop = ("__pydantic_ai__", ClientPrompt.KEY)
    marks = {key: mark for key, mark in (message.metadata or {}).items() if key not in drop}
    results = replace(message, parts=message.parts[:at], metadata=marks or None)
    return [results, replace(message, parts=message.parts[at:])]


def _loaded(
    steps: Iterable[Message], calls: dict[str, AssistantMessage], run_id: str | None
) -> list[ModelMessage]:
    steps = [step for step in steps if not isinstance(step, ActivityMessage)]
    made = {name for step in steps if isinstance(step, AssistantMessage) for name in _told(step)}
    # The adapter names a result after its call, so one that is told apart from it is lent it.
    asked = [
        calls[step.tool_call_id]
        for step in steps
        if isinstance(step, ToolMessage)
        and f"call {step.tool_call_id}" not in made
        and step.tool_call_id in calls
    ]
    loaded = OutcomeAGUIAdapter.load_messages([*asked, *steps])
    return [replace(message, run_id=run_id) for message in loaded[bool(asked) :]]


def _told(message: Message) -> list[str]:
    """What names ``message`` in a history: its calls, the call it answers, or its prompt's id."""
    if isinstance(message, AssistantMessage):
        return [f"call {call.id}" for call in message.tool_calls or ()]
    if isinstance(message, ToolMessage):
        return [f"result {message.tool_call_id}"]
    return [f"prompt {message.id}"] if isinstance(message, UserMessage) else []


def _names(message: ModelMessage) -> list[str]:
    named = [
        f"{'call' if part.part_kind == 'tool-call' else 'result'} {part.tool_call_id}"
        for part in message.parts
        if part.part_kind == "tool-call"
        or part.part_kind == "tool-return"
        or part.part_kind == "retry-prompt"
    ]
    return [*named, f"prompt {get_ui_message_id(message)}"]


__all__ = ["with_logged_steps"]
