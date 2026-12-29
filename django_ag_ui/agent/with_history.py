from __future__ import annotations

from collections.abc import Sequence
from itertools import groupby

from ag_ui.core import ActivityMessage, Message, UserMessage

from django_ag_ui.agent.message_key import message_key
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.agent.with_deliveries import with_deliveries


def with_history(
    row: Sequence[Message],
    history: Sequence[tuple[Message, bool]],
    listed: Sequence[ThreadPrompt],
    *,
    compacted: bool,
) -> list[Message]:
    """The turns ``row`` shares with a run's ``history``, then what that run's history adds."""
    asks = [isinstance(m, UserMessage) and (sent or not listed) for m, sent in history]
    asked = {m.id: ThreadPrompt.of(m) for (m, _), ask in zip(history, asks, strict=True) if ask}  # ty: ignore[invalid-argument-type]
    asked |= {one.id: one for one in listed}
    shared: set[str] = set()
    at, since = 0, None
    for place, message in enumerate(row, 1):
        if not isinstance(message, UserMessage) or message.id not in asked or place < at:
            continue
        if not all(asked[message.id].likeness(message)):
            break
        shared.add(message.id)
        at = place
        first = next((p for p, (m, _) in enumerate(history, 1) if m.id == message.id), None)
        since = first
        last = next((p for p, ask in enumerate(asks) if ask and p >= (first or 0)), len(history))
        steps = [m for m, _ in history[first or 0 : last]] if first is not None else []
        if not steps:
            following = row[place] if place < len(row) else None
            if isinstance(following, UserMessage) and following.id in asked:
                continue
            if not compacted and last < len(history):
                break
            at = next(
                (p for p, m in enumerate(row[at:], at) if isinstance(m, UserMessage)), len(row)
            )
            continue
        end = _after(row, at, steps)
        if end is None:
            break
        at, since = end, last
    while at < len(row) and isinstance(row[at], ActivityMessage):
        at += 1
    thread = [*row[:at]]
    if since is None:
        since = next((p for p, ask in enumerate(asks) if ask), len(history))
        held = {message_key(m) for m in thread}
        if since and message_key(history[since - 1][0]) not in held:
            since = 0
    copies = zip(history[since:], asks[since:], strict=True)
    for ask, turn in groupby(copies, key=lambda copy: copy[1]):
        added = [m for (m, _), _ in turn if m.id not in shared]
        if ask:
            added = [m for m in added if not listed or any(_is(one, m) for one in listed)]
            shared |= {m.id for m in added} if len({m.id for m in added}) == len(added) else set()
        else:
            added = strip_binary_content(with_deliveries(added))
        thread += added
    return thread


def _after(row: Sequence[Message], at: int, steps: Sequence[Message]) -> int | None:
    """Where the turn that ends as ``steps`` do ends in ``row``, or ``None`` if none does."""
    keys = [message_key(m) for m in row]
    for key in map(message_key, steps):
        if key in keys[at:]:
            at = keys.index(key, at) + 1
    return at if at and keys[at - 1] == message_key(steps[-1]) else None


def _is(one: ThreadPrompt, message: Message) -> bool:
    if not isinstance(message, UserMessage) or one.id != message.id:
        return False
    text, files = one.likeness(message)
    return text or (files and bool(one.files))


__all__ = ["with_history"]
