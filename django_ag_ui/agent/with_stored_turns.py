from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

from ag_ui.core import ActivityMessage, Message, ReasoningMessage, UserMessage

_NO_REPLY = (ActivityMessage, ReasoningMessage, UserMessage)
_Turn = tuple[list[Message], list[Message]]


def with_stored_turns(
    messages: Sequence[Message], stored: Iterable[Sequence[Message]], prompts: Collection[str]
) -> list[Message]:
    """A turn answered the same in ``stored`` keeps the ids and notes that are stored with it."""
    held: dict[object, list[Message]] = {}
    for thread in stored:
        for asked, answer in _turns(thread, prompts):
            held.setdefault(_reads(asked, answer), answer)
    out: list[Message] = []
    for asked, answer in _turns(messages, prompts):
        said = {str(message.content) for message in answer}
        stored_answer = held.get(_reads(asked, answer), answer)
        out += asked
        out += [
            m for m in stored_answer if not isinstance(m, UserMessage) or str(m.content) in said
        ]
    return out


def _turns(messages: Sequence[Message], prompts: Collection[str]) -> list[_Turn]:
    turns: list[_Turn] = [([], [])]
    for message in messages:
        asks = isinstance(message, UserMessage) and message.id in prompts
        if asks and turns[-1][1]:
            turns.append(([], []))
        turns[-1][0 if asks else 1].append(message)
    return turns


def _reads(asked: Sequence[Message], answer: Sequence[Message]) -> object:
    replies = [m for m in answer if not isinstance(m, _NO_REPLY)]
    said = [
        (
            message.role,
            str(message.content),
            tuple(call.id for call in getattr(message, "tool_calls", None) or []),
            getattr(message, "tool_call_id", None),
        )
        for message in replies
    ]
    return asked[-1].id if asked else None, tuple(said)


__all__ = ["with_stored_turns"]
