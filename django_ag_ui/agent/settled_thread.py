from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from ag_ui.core import ActivityMessage, AssistantMessage, Message, ToolMessage, UserMessage

from django_ag_ui.agent.message_key import message_key
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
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
    sent = _sent_whole(logged, row, told)
    left = logged.left.difference(message.id for message in row)
    thread = [*_less_unread(_before(logged, sent), left, told), *steps]
    thread = _as_stored(thread, row, logged, sent)
    held = {message_key(message) for message in made}
    known = max((at for at, step in enumerate(steps, 1) if message_key(step) in held), default=0)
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
            known.setdefault(message_key(message), []).append(message.metadata)
    out: list[Message] = []
    for message in reversed(thread):
        if isinstance(message, AssistantMessage) and (found := known.get(message_key(message))):
            metadata = found.pop()
            if message.metadata is None and metadata:
                message = message.model_copy(update={"metadata": metadata})
        out.append(message)
    return out[::-1]


def _calls(message: Message) -> list[str]:
    calls = message.tool_calls if isinstance(message, AssistantMessage) else None
    return [call.id for call in calls or ()]


def _sent_whole(
    logged: LoggedThread, row: Sequence[Message], told: Sequence[Message]
) -> dict[str, UserMessage]:
    """The prompts the copy has without their files: each by its digest, or as last ``told``."""
    last = [m for m in [*told, *logged.queued.values()] if isinstance(m, UserMessage)]
    exact = [m for m in [*row, *last] if isinstance(m, UserMessage) and _digest(m) is not None]
    found = {message.id: message for message in last if message.id in logged.cut}
    return found | {m.id: m for m in exact if _digest(m) == logged.cut.get(m.id)}


def _digest(message: UserMessage) -> str | None:
    """What the copy names ``message`` by, if it has files that the copy leaves out."""
    return ThreadBeforeRun.entry([message])["value"]["cut"].get(message.id)


def _before(logged: LoggedThread, sent: Mapping[str, UserMessage]) -> list[Message]:
    whole = [m for m in logged.before if "role" in m]
    named = {message.id: message for message in messages_from_jsonable(whole)}
    before: list[Message] = []
    for held in logged.before:
        message = named.get(held["id"])
        if message is not None and message.subagent_run_id is not None:
            continue
        if held["id"] in sent:
            message = sent[held["id"]]
        if message is not None:
            before.append(message)
    return split_saved_run(before)[0]


def _less_unread(
    before: Sequence[Message], left: Collection[str], told: Sequence[Message]
) -> list[Message]:
    """``before`` less the steps ``left`` of a prompt sent again, once the snapshot lost them."""
    read = {message_key(message) for message in told}
    kept: list[Message] = []
    is_read = True
    for message in before:
        if message.id not in left:
            is_read = True
        elif not isinstance(message, ActivityMessage):
            is_read = message_key(message) in read
        if is_read:
            kept.append(message)
    return kept


def _as_stored(
    thread: Sequence[Message],
    row: Sequence[Message],
    logged: LoggedThread,
    whole: Mapping[str, UserMessage],
) -> list[Message]:
    """``thread`` as ``row`` has it up to the last message of both, less a prompt sent again."""
    places = {message.id: at for at, message in enumerate(row)}
    sent = {message.id: message for message in thread if message.id in logged.turn}
    lost = logged.cut.keys() - whole.keys()

    def as_held(message: Message, stored: Message) -> Message:
        return stored if _reads_alike(message, stored, lost) else message

    out = [as_held(m, row[places[m.id]]) if m.id in sent and m.id in places else m for m in thread]
    last = max(
        (
            at
            for at, m in enumerate(thread)
            if m.id in places
            and m.id not in sent
            and (logged.follows_row or _reads_alike(m, row[places[m.id]], lost))
        ),
        default=None,
    )
    if last is None:
        return out
    ahead = {message.id for message in thread[: last + 1]}
    told = [
        as_held(sent[m.id], m) if m.id in sent else m
        for m in row[: places[thread[last].id] + 1]
        if m.id not in sent or m.id in ahead
    ]
    return [*told, *out[last + 1 :]]


def _reads_alike(message: Message, stored: Message, lost: Collection[str]) -> bool:
    """Whether ``stored`` is the prompt ``message``, or that less files a host took out of it."""
    if not isinstance(message, UserMessage) or not isinstance(stored, UserMessage):
        return True
    posted, held = ThreadPrompt.of(message), ThreadPrompt.of(stored)
    same_files = message.id in lost or {*held.files} <= {*posted.files}
    return posted.text == held.text and same_files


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
