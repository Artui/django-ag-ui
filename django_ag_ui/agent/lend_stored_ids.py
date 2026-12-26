from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence

from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    Message,
    ReasoningMessage,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.view_stamp import view_stamp


def lend_stored_ids(
    messages: Sequence[Message],
    stored: Sequence[Message],
    *,
    reserved: Collection[str] = (),
    named: Collection[str] = (),
    prompts_by_id: bool = False,
) -> list[Message]:
    """``messages`` under their ``stored`` ids, but no reply to a ``named`` prompt that has none."""
    rows: dict[str, list[tuple[object, str, int]]] = {}
    for position, message in enumerate(stored):
        keyed = _kind_and_key(message)
        if keyed is not None:
            rows.setdefault(keyed[0], []).append((keyed[1], message.id, position))
    cursors: Counter[str] = Counter()
    rows_held = _paired_activities(messages, stored)
    activities = {position: found.id for position, found in rows_held.items()}
    taken = set(reserved)
    carried = {message.id for message in messages} - _freed(messages, activities, taken)
    held = {message.id for message in stored}
    out: list[Message] = []
    strayed = False
    for position, message in enumerate(messages):
        strayed = strayed and message.id not in held
        if isinstance(message, ActivityMessage):
            lent = activities.get(position)
        elif isinstance(message, UserMessage):
            lent = _user_match(
                rows,
                cursors,
                message,
                held,
                by_content=not (prompts_by_id or strayed or message.id in named),
            )
            lacked = lent is None and message.id not in held
            strayed = lacked and (strayed or message.id in named)
        elif (keyed := _kind_and_key(message)) is None or (strayed and keyed[0] not in _ANCHORED):
            lent = None
        else:
            lent = _next_match(rows, cursors, *keyed, anchors=keyed[0] in _ANCHORED)
        if lent is None or lent in taken or lent in carried:
            out.append(message)
            continue
        taken.add(lent)
        out.append(message.model_copy(update={"id": lent, **_stamp(rows_held.get(position))}))
    return out


def _stamp(found: ActivityMessage | None) -> dict[str, object]:
    """The content update that keeps the connector stamp the stored activity ``found`` carries."""
    if found is None or not view_stamp(found.activity_type, found.content):
        return {}
    return {"content": found.content}


_ANCHORED = frozenset({"tool", "calls"})


def _freed(messages: Sequence[Message], activities: dict[int, str], taken: set[str]) -> set[str]:
    """The ids activities give up for stored ones, which a merged request had put on them."""
    ids = Counter(message.id for message in messages)
    return {
        messages[position].id
        for position, lent in activities.items()
        if lent not in ids and lent not in taken
    }


def _kind_and_key(message: Message) -> tuple[str, object] | None:
    """The kind a message is matched within, and the key it is matched by."""
    if isinstance(message, UserMessage):
        return "user", _prompt_key(message)
    if isinstance(message, ToolMessage):
        return "tool", message.tool_call_id
    if isinstance(message, AssistantMessage):
        if message.tool_calls:
            return "calls", tuple(call.id for call in message.tool_calls)
        return "text", _flat(message.content)
    if isinstance(message, ReasoningMessage):
        return "reasoning", _flat(message.content)
    return None


def _paired_activities(
    messages: Sequence[Message], stored: Sequence[Message]
) -> dict[int, ActivityMessage]:
    """The stored activity each dumped one pairs with, by the dumped one's index in ``messages``."""
    dumped: dict[str, list[tuple[int, ActivityMessage]]] = {}
    for position, message in enumerate(messages):
        if isinstance(message, ActivityMessage):
            dumped.setdefault(message.activity_type, []).append((position, message))
    held: dict[str, list[ActivityMessage]] = {}
    for message in strip_binary_content(stored):
        if isinstance(message, ActivityMessage):
            held.setdefault(message.activity_type, []).append(message)
    paired: dict[int, ActivityMessage] = {}
    for activity_type, wanted in dumped.items():
        row = held.get(activity_type, [])[: len(wanted)]
        if len(row) < len(wanted):
            continue
        pairs = list(zip(wanted, row, strict=True))
        if all(_unstamped(found) == message.content for (_, message), found in pairs):
            paired.update({position: found for (position, _), found in pairs})
    return paired


def _unstamped(found: ActivityMessage) -> dict[str, object]:
    """A stored activity's content without its connector stamp, which a dump never carries."""
    stamp = view_stamp(found.activity_type, found.content)
    return {key: value for key, value in found.content.items() if key not in stamp}


def _user_match(
    rows: dict[str, list[tuple[object, str, int]]],
    cursors: Counter[str],
    message: UserMessage,
    held: set[str],
    *,
    by_content: bool,
) -> str | None:
    """A fresh-id prompt matched by content; one under a stored id keeps it and its place."""
    if message.id in held:
        return _next_match(rows, cursors, "user", message.id, by_id=True, anchors=True)
    return _next_match(rows, cursors, "user", _prompt_key(message)) if by_content else None


def _prompt_key(message: UserMessage) -> str:
    """What a prompt says, without the inline files a dumped one has lost and a stored one keeps."""
    said = next(iter(strip_binary_content([message])), message)
    return said.model_dump_json(include={"content"})


def _next_match(
    rows: dict[str, list[tuple[object, str, int]]],
    cursors: Counter[str],
    kind: str,
    key: object,
    *,
    by_id: bool = False,
    anchors: bool = False,
) -> str | None:
    """The id of the next row message of ``kind`` with ``key`` (or that id), consuming up to it."""
    row = rows.get(kind, [])
    for index in range(cursors[kind], len(row)):
        if row[index][1 if by_id else 0] == key:
            cursors[kind] = index + 1
            if anchors:
                _move_past(rows, cursors, row[index][2])
            return row[index][1]
    return None


def _move_past(
    rows: dict[str, list[tuple[object, str, int]]], cursors: Counter[str], position: int
) -> None:
    """Move every kind's cursor past row ``position``: an exact match fixes where the dump is."""
    for kind, row in rows.items():
        while cursors[kind] < len(row) and row[cursors[kind]][2] <= position:
            cursors[kind] += 1


def _flat(text: str | None) -> str:
    return (text or "").replace("\n", "")


__all__ = ["lend_stored_ids"]
