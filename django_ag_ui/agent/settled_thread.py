from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from ag_ui.core import AssistantMessage, Message, ReasoningMessage, ToolMessage, UserMessage

from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.utils import messages_from_jsonable


def settled_thread(
    logged: LoggedThread,
    row: Sequence[Message],
    *,
    told: Sequence[Message],
    made: Sequence[Message],
    waiting: Collection[str],
) -> tuple[list[Message], list[Message]]:
    """The thread the ``logged`` run left, and the steps at its end that its snapshot lacks."""
    streamed = logged.transcript.streamed()
    calls = {name for message in [*streamed, *made] for name in _calls(message)}
    made = [m for m in made if not isinstance(m, ToolMessage) or m.tool_call_id in calls]
    steps = strip_binary_content(logged.transcript.with_streamed_steps(made, compacted=True))
    steps = _closed(_unbroken(steps, streamed, made), waiting)
    thread = [*_before(logged, told), *steps]
    thread = _as_stored(thread, row, logged)
    held = {_key(message) for message in made}
    known = max((at for at, step in enumerate(steps, 1) if _key(step) in held), default=0)
    return _with_models(thread, told), steps[known:]


def _unbroken(
    steps: Sequence[Message], streamed: Sequence[Message], made: Sequence[Message]
) -> list[Message]:
    """``steps`` with the answer whose end never reached the log as the snapshot has it."""
    begun, whole = streamed[-1], made[-1] if made else None
    if not isinstance(begun, AssistantMessage) or not isinstance(whole, AssistantMessage):
        return [*steps]
    cut = begun.content or ""
    if begun.tool_calls or not cut or cut == whole.content:
        return [*steps]
    if not (whole.content or "").startswith(cut):
        return [*steps]
    kept = [step for step in steps if step.id != begun.id]
    return [
        step.model_copy(update={"id": begun.id}) if step.id == whole.id else step for step in kept
    ]


def _with_models(thread: Sequence[Message], told: Sequence[Message]) -> list[Message]:
    """``thread``, each answer that does not name its model with what the snapshot says of it."""
    known: dict[object, list[Any]] = {}
    for message in told:
        if isinstance(message, AssistantMessage):
            known.setdefault(_key(message), []).append(message.metadata)
    out: list[Message] = []
    for message in reversed(thread):
        if isinstance(message, AssistantMessage) and (found := known.get(_key(message))):
            metadata = found.pop()
            if message.metadata is None and metadata:
                message = message.model_copy(update={"metadata": metadata})
        out.append(message)
    return out[::-1]


def _calls(message: Message) -> list[str]:
    calls = message.tool_calls if isinstance(message, AssistantMessage) else None
    return [call.id for call in calls or ()]


def _key(message: Message) -> object:
    if isinstance(message, ToolMessage):
        return "result", message.tool_call_id
    if calls := _calls(message):
        return "calls", tuple(calls)
    if isinstance(message, (AssistantMessage, ReasoningMessage)):
        return message.role, (message.content or "").replace("\n", "")
    return message.role, message.id


def _before(logged: LoggedThread, told: Sequence[Message]) -> list[Message]:
    sent = {message.id: message for message in told if isinstance(message, UserMessage)}
    whole = [m for m in logged.before if "role" in m]
    named = {message.id: message for message in messages_from_jsonable(whole)}
    before: list[Message] = []
    for held in logged.before:
        message = named.get(held["id"])
        if message is not None and message.subagent_run_id is not None:
            continue
        if held["id"] in logged.cut and held["id"] in sent:
            message = sent[held["id"]]
        if message is not None:
            before.append(message)
    return split_saved_run(before)[0]


def _as_stored(
    thread: Sequence[Message], row: Sequence[Message], logged: LoggedThread
) -> list[Message]:
    """``thread`` as ``row`` has it up to the last message of both, less a prompt sent again."""
    places = {message.id: at for at, message in enumerate(row)}
    sent = {message.id: message for message in thread if message.id in logged.turn}
    out = [_whole(m, row[places[m.id]]) if m.id in sent and m.id in places else m for m in thread]
    last = max(
        (
            at
            for at, m in enumerate(thread)
            if m.id in places
            and m.id not in sent
            and (logged.follows_row or _reads_alike(m, row[places[m.id]]))
        ),
        default=None,
    )
    if last is None:
        return out
    ahead = {message.id for message in thread[: last + 1]}
    told = [
        _whole(sent[m.id], m) if m.id in sent else m
        for m in row[: places[thread[last].id] + 1]
        if m.id not in sent or m.id in ahead
    ]
    return [*told, *out[last + 1 :]]


def _whole(message: Message, stored: Message) -> Message:
    """The prompt ``message`` as ``stored``, which has its files, where they say the same."""
    if not isinstance(message, UserMessage) or not isinstance(stored, UserMessage):
        return stored
    return stored if _text(message) == _text(stored) else message


def _reads_alike(message: Message, stored: Message) -> bool:
    if not isinstance(message, UserMessage) or not isinstance(stored, UserMessage):
        return True
    return _text(message) == _text(stored)


def _text(prompt: UserMessage) -> str:
    return said_prompts(prompt)[0].text


def _closed(steps: Sequence[Message], waiting: Collection[str]) -> list[Message]:
    """``steps`` less the calls that never got a result, save one that something waits on."""
    done = {m.tool_call_id for m in steps if isinstance(m, ToolMessage)} | {*waiting}
    kept: list[Message] = []
    for message in steps:
        calls = message.tool_calls if isinstance(message, AssistantMessage) else None
        left = [call for call in calls or () if call.id in done]
        if len(left) == len(calls or ()):
            kept.append(message)
        elif left or message.content:
            kept.append(message.model_copy(update={"tool_calls": left or None}))
    return kept


__all__ = ["settled_thread"]
