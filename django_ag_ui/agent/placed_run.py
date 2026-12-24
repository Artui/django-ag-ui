from __future__ import annotations

from collections.abc import Mapping, Sequence

from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    Message,
    ReasoningMessage,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.is_copied_prompt import is_copied_prompt
from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.types.said_prompt import SaidPrompt
from django_ag_ui.agent.view_stamp import view_stamp


def placed_run(
    run: Sequence[Message],
    row: Sequence[Message],
    *,
    earlier: Sequence[Message] = (),
    prompts: Mapping[str, SaidPrompt],
) -> tuple[list[Message], list[Message] | None]:
    """A compacted history's last ``run`` under its ``row`` ids, and what an unplaced one adds."""
    turns = _turns(row)
    exact = _exact(run, row)
    if exact:
        at = max(exact, key=lambda index: exact[index])
        turn = next(turn for turn in turns if exact[at] in turn)
        found = _matched(run[at + 1 :], row, range(exact[at] + 1, turn.stop), prompts)
        return _lent(run, row, {**exact, **{at + 1 + i: held for i, held in found.items()}}), None
    past = max(_exact(earlier, row).values(), default=-1)
    told = _telling(run)
    same = [
        turn
        for turn in turns
        if turn.stop > past + 1
        and _may_hold_a_later_run(row, turn, past)
        and len(_matched(told, row, turn, prompts)) == len(told)
    ]
    if not same:
        return [], list(run)
    found = _matched(run, row, same[-1], prompts)
    lent = _lent(run, row, found)
    return (lent, None) if len(same) == 1 else ([], lent[max(found, default=-1) + 1 :])


def _turns(row: Sequence[Message]) -> list[range]:
    """Where each turn of ``row`` lies: from a prompt the client posted to the next one."""
    starts = [
        index
        for index, message in enumerate(row)
        if isinstance(message, UserMessage) and not is_sent_by_tool(message)
    ]
    ends = [*starts, len(row)]
    return [range(start, end) for start, end in zip([0, *starts], ends, strict=True)]


def _may_hold_a_later_run(row: Sequence[Message], turn: range, past: int) -> bool:
    """Whether a run after the one at ``past`` may be in ``turn``: one that answered a call is."""
    return past not in turn or any(isinstance(row[index], ToolMessage) for index in turn)


def _telling(run: Sequence[Message]) -> list[Message]:
    """What tells a run with no id left: what it says, or its reasoning where it says nothing."""
    said: list[Message] = [
        m for m in run if isinstance(m, UserMessage | AssistantMessage) and m.content
    ]
    return said or [message for message in run if isinstance(message, ReasoningMessage)]


def _exact(run: Sequence[Message], row: Sequence[Message]) -> dict[int, int]:
    """The place in ``row`` of each prompt, call and result of ``run`` that an id tells."""
    places = {name: place for place, message in enumerate(row) for name in _names(message)}
    return {
        index: places[name]
        for index, message in enumerate(run)
        for name in _names(message)
        if name in places
    }


def _names(message: Message) -> list[tuple[str, str]]:
    if isinstance(message, UserMessage):
        return [("prompt", message.id)]
    if isinstance(message, ToolMessage):
        return [("result", message.tool_call_id)]
    if isinstance(message, AssistantMessage):
        return [("call", call.id) for call in message.tool_calls or ()]
    return []


def _matched(
    run: Sequence[Message], row: Sequence[Message], within: range, prompts: Mapping[str, SaidPrompt]
) -> dict[int, int]:
    """The last place ``within`` ``row`` of each message of ``run``, each kind in its order."""
    left: dict[str, list[tuple[object, int]]] = {}
    for place in within:
        for one in said_prompts(row[place]):
            left.setdefault("user", []).append((one, place))
        kind, key = _kind_and_key(row[place])
        left.setdefault(kind, []).append((key, place))
    found: dict[int, int] = {}
    for index in range(len(run) - 1, -1, -1):
        kind, key = _kind_and_key(run[index])
        if isinstance(run[index], UserMessage):
            kind, key = "user", prompts.get(run[index].id) or said_prompts(run[index])[0]
        held = left.get(kind, [])
        for at in range(len(held) - 1, -1, -1):
            if _reads_as(key, held[at][0]):
                found[index] = held[at][1]
                del held[at:]
                break
    return found


def _kind_and_key(message: Message) -> tuple[str, object]:
    """The kind a message with no id of its own is matched within, and what it is matched by."""
    if isinstance(message, ActivityMessage):
        stamp = view_stamp(message.activity_type, message.content)
        shown = {name: value for name, value in message.content.items() if name not in stamp}
        return f"activity {message.activity_type}", shown
    if isinstance(message, AssistantMessage) and message.tool_calls:
        return "calls", message.id
    return message.role, (str(message.content or "")).replace("\n", "")


def _reads_as(said: object, stored: object) -> bool:
    if isinstance(said, SaidPrompt) and isinstance(stored, SaidPrompt):
        return is_copied_prompt(said, stored)
    return said == stored


def _lent(
    run: Sequence[Message], row: Sequence[Message], found: Mapping[int, int]
) -> list[Message]:
    """``run``, each message that was ``found`` under the id ``row`` holds it by."""
    return [
        message.model_copy(update={"id": row[found[index]].id}) if index in found else message
        for index, message in enumerate(run)
    ]


__all__ = ["placed_run"]
