from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import ActivityMessage, Message, ReasoningMessage, UserMessage


def agreed_ids(posted: Sequence[Message], stored: Sequence[Message]) -> set[str]:
    """The ids both threads open with, past a prompt that only one of them has there."""
    one, other = {message.id for message in posted}, {message.id for message in stored}
    ours, theirs = _said(posted, other), _said(stored, one)
    agreed: set[str] = set()
    while ours and theirs:
        if ours[-1].id == theirs[-1].id:
            agreed.add(ours.pop().id)
            theirs.pop()
            continue
        added = isinstance(ours[-1], UserMessage) and ours[-1].id not in other
        extra = isinstance(theirs[-1], UserMessage) and theirs[-1].id not in one
        if added == extra:
            break
        (ours if added else theirs).pop()
    return agreed


def _said(messages: Sequence[Message], known: set[str]) -> list[Message]:
    """``messages``, last first, without the activities and the thoughts not ``known``."""
    said = [m for m in messages if not isinstance(m, ActivityMessage)]
    return [m for m in reversed(said) if m.id in known or not isinstance(m, ReasoningMessage)]


__all__ = ["agreed_ids"]
