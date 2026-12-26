from __future__ import annotations

from collections.abc import Collection, Sequence
from itertools import takewhile

from ag_ui.core import ActivityMessage, Message, ReasoningMessage, UserMessage

from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

_NO_REPLY = (ActivityMessage, ReasoningMessage, UserMessage)


def with_stored_turns(
    messages: Sequence[Message],
    stored: Sequence[Sequence[Message]],
    prompts: Collection[str],
    *,
    added: Collection[str] = (),
) -> list[Message]:
    """A turn answered the same in ``stored`` keeps the ids and notes that are stored with it."""
    out: list[Message] = []
    at = 0
    while at < len(messages):
        start = at
        while at < len(messages) and _asks(messages[at], prompts):
            at += 1
        asked = messages[at - 1].id if at > start else None
        out += messages[start:at]
        start = at
        while at < len(messages) and not _asks(messages[at], prompts):
            at += 1
        answer = messages[start:at]
        said = {*added, *(str(message.content) for message in answer)}
        found = (_stored_answer(asked, answer, thread, said, prompts) for thread in stored)
        held = next((one for one in found if one is not None), answer)
        out += _with_notes_of(answer, held)
    return out


def _asks(message: Message, prompts: Collection[str]) -> bool:
    return isinstance(message, UserMessage) and message.id in prompts


def _stored_answer(
    asked: str | None,
    answer: Sequence[Message],
    thread: Sequence[Message],
    said: Collection[str],
    prompts: Collection[str],
) -> list[Message] | None:
    left = [_reads(message) for message in answer if not isinstance(message, _NO_REPLY)]
    start = next((at for at, m in enumerate(thread, 1) if m.id == asked), None)
    if not left or (start is None and asked is not None):
        return None
    out: list[Message] = []
    for message in thread[start or 0 :]:
        if _asks(message, prompts) or _is_unsaid(message, said):
            if not left:
                break
        elif isinstance(message, _NO_REPLY):
            out.append(message)
        elif left and _reads(message) == left[0]:
            out.append(message)
            left.pop(0)
        else:
            break
    return None if left else out


def _with_notes_of(answer: Sequence[Message], held: Sequence[Message]) -> list[Message]:
    """``held``, which says the same, with what a tool enqueued in ``answer`` and it lacks."""
    told = {message.id for message in held}
    out = list(held)
    last: Message | None = None
    for message in answer:
        if not isinstance(message, _NO_REPLY):
            last = message
        elif _is_enqueued(message) and message.id not in told:
            reads = None if last is None else _reads(last)
            at = next((n for n, one in enumerate(out, 1) if _reads(one) == reads), 0)
            at += len(list(takewhile(lambda one: isinstance(one, ActivityMessage), out[at:])))
            out.insert(at, message)
    return out


def _is_enqueued(message: Message) -> bool:
    enqueued = ENQUEUED_MESSAGES_ACTIVITY_TYPE
    return isinstance(message, ActivityMessage) and message.activity_type == enqueued


def _is_unsaid(message: Message, said: Collection[str]) -> bool:
    return isinstance(message, UserMessage) and str(message.content) not in said


def _reads(message: Message) -> object:
    calls = [call.id for call in getattr(message, "tool_calls", None) or []]
    return message.role, str(message.content), calls, getattr(message, "tool_call_id", None)


__all__ = ["with_stored_turns"]
