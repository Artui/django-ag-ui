from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import ActivityMessage, Message, ToolMessage, UserMessage

from django_ag_ui.agent.calls_of import calls_of
from django_ag_ui.agent.message_key import message_key
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.agent.with_deliveries import with_deliveries
from django_ag_ui.agent.with_new_turn import with_new_turn


def with_history(
    row: Sequence[Message],
    history: Sequence[tuple[Message, bool]],
    listed: Sequence[ThreadPrompt],
    *,
    compacted: bool,
    waiting: Collection[str],
    unmarked: bool = False,
) -> list[Message]:
    """The turns ``row`` shares with a run's ``history``, then what that run's history adds."""
    asks = [isinstance(m, UserMessage) and (sent or not listed) for m, sent in history]
    asked = {m.id: ThreadPrompt.of(m) for (m, _), ask in zip(history, asks, strict=True) if ask}  # ty: ignore[invalid-argument-type]
    asked |= {one.id: one for one in listed}
    names = {one.id for one in listed} or {*asked}
    told = {message.id for message, _ in history}
    compacted = compacted or not names <= told
    order = [*names] if not listed else [one.id for one in listed]
    lost = {one for one in told & names if one not in {m.id for m in row}}
    at, since = 0, None
    for place, message in enumerate(row, 1):
        if not isinstance(message, UserMessage) or message.id not in asked or place < at:
            continue
        turn = _turn_end(row, place)
        if compacted and message.id not in told and message.id != listed[-1].id:
            at = turn
            continue
        if not all(asked[message.id].likeness(message)):
            break
        before = at, since
        at = place
        first = max((p for p, (m, _) in enumerate(history, 1) if m.id == message.id), default=None)
        if first is None and listed and message.id == listed[-1].id:
            first = since or 0
        since = first
        last = next((p for p, ask in enumerate(asks) if ask and p >= (first or 0)), len(history))
        steps = [m for m, _ in history[first or 0 : last]] if first is not None else []
        if not steps or (compacted and _is_noted(row[place:turn], steps)):
            following = row[place] if place < len(row) else None
            if isinstance(following, UserMessage) and following.id in asked:
                continue
            if not compacted and last < len(history):
                answered = _after(row, at, [m for m, _ in history[: (first or 1) - 1]])
                if first is None or answered is None:
                    break
                turn = answered
            at = turn
            continue
        end = _after(row, at, steps)
        if end is None:
            following = {one.id for one in listed[order.index(message.id) + 1 :][:1]}
            following |= {m.id for m in row[turn : turn + 1]}
            if not compacted or not following & (names - told):
                earlier = [m for m, _ in history[: (first or 1) - 1]]
                held = {message_key(m) for m in row[:place]}
                missing = any(message_key(m) not in held for m in earlier)
                if missing or lost & {*order[: order.index(message.id)]}:
                    at, since = before
                break
            at = turn
            continue
        at, since = end, last
    if not at and compacted and unmarked and not any(m.id in asked for m in row):
        at = len(row)
    while at < len(row) and isinstance(row[at], ActivityMessage):
        at += 1
    thread = [*row[:at]]
    if since is None:
        since = next((p for p, ask in enumerate(asks) if ask), len(history))
        held = {message_key(m) for m in thread}
        if since and message_key(history[since - 1][0]) not in held:
            since = 0
        if not _holds_calls(held, [m for m, _ in history[:since]]):
            since = next(p for p, (m, _) in enumerate(history) if message_key(m) not in held)
    posted = [*asks]
    for at, (message, _) in enumerate(history):
        posted[at] |= isinstance(message, ToolMessage) and at > 0 and posted[at - 1]
    turns: list[tuple[bool, list[Message]]] = []
    for (message, _), new in zip(history[since:], posted[since:], strict=True):
        if turns and turns[-1][0] == new and message.id not in {m.id for m in turns[-1][1]}:
            turns[-1][1].append(message)
        else:
            turns.append((new, [message]))
    for new, told in turns:
        if new:
            kept, added = with_new_turn(thread, told, waiting=waiting, resumes=False)
            thread = [*kept, *added]
        else:
            held = {m.id for m in thread if isinstance(m, ActivityMessage)}
            thread += [m for m in strip_binary_content(with_deliveries(told)) if m.id not in held]
    gone = {m.id for (m, _), ask in zip(history, asks, strict=True) if ask} - names
    return [m for m in thread if m.id not in gone or not isinstance(m, UserMessage)]


def _turn_end(row: Sequence[Message], at: int) -> int:
    """Where the turn that ``row`` is in at ``at`` ends."""
    return next((p for p, m in enumerate(row[at:], at) if isinstance(m, UserMessage)), len(row))


def _is_noted(turn: Sequence[Message], steps: Sequence[Message]) -> bool:
    """Whether ``steps`` are only activities, or enqueued notes that ``turn`` holds as such."""
    held = {m.id for m in turn if isinstance(m, ActivityMessage)}
    marks = [
        (m.metadata or {}).get(Delivery.KEY) for m in steps if not isinstance(m, ActivityMessage)
    ]
    return all(isinstance(mark, Delivery) and mark.enqueue_id in held for mark in marks)


def _after(row: Sequence[Message], at: int, steps: Sequence[Message]) -> int | None:
    """Where the turn that ends as ``steps`` do ends in ``row``, or ``None`` if none does."""
    keys = [message_key(m) for m in row]
    if not _holds_calls(keys, steps):
        return None
    for key in map(message_key, steps):
        if key in keys[at:]:
            at = keys.index(key, at) + 1
    return at if at and steps and keys[at - 1] == message_key(steps[-1]) else None


def _holds_calls(keys: Collection[object], steps: Sequence[Message]) -> bool:
    """Whether ``keys`` has each call and result of ``steps``, as two answers can read the same."""
    calls = [m for m in steps if calls_of(m) or isinstance(m, ToolMessage)]
    return all(message_key(m) in keys for m in calls)


__all__ = ["with_history"]
