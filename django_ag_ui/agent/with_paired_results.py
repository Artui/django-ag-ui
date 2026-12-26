from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

from ag_ui.core import AssistantMessage, Message, ToolCall, ToolMessage, UserMessage

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.types.delivery import Delivery


def with_paired_results(
    thread: Sequence[Message], history: Sequence[Message], *, stored: Collection[str]
) -> list[Message]:
    """``thread`` with the call of each result not ``stored`` yet, or without one that has none."""
    out = list(thread)
    for index in reversed(range(len(history))):
        made = _made(out)
        lacking = [call for call in _calls(history[index]) if call.id not in made]
        found = _results(out, {call.id for call in lacking})
        if any(result.id not in stored for result in found):
            others = {call.id for call in lacking} - {result.tool_call_id for result in found}
            _put_back(out, history, index, lacking, _results(history, others))
    made = _made(out)
    return [
        message
        for message in out
        if not isinstance(message, ToolMessage)
        or message.id in stored
        or message.tool_call_id in made
    ]


def _put_back(
    out: list[Message],
    history: Sequence[Message],
    index: int,
    lacking: list[ToolCall],
    results: list[ToolMessage],
) -> None:
    """Give ``out`` the ``lacking`` calls of ``history[index]``, in their step or as their turn."""
    ids = {call.id for call in _calls(history[index])}
    for place, held in enumerate(out):
        if held.id == history[index].id or not ids.isdisjoint(_made([held])):
            calls = [*_calls(held), *lacking]
            out[place : place + 1] = [held.model_copy(update={"tool_calls": calls}), *results]
            return
    names = [held.id for held in out]
    start = _start_of_turn(history, index, names)
    if _begins_a_turn(history, start):
        later = {message.id for message in history[index:]}
        place = next(i for i, name in enumerate(names) if name in later)
    else:
        place = names.index(history[start - 1].id) + 1
    out[place:place] = [*history[start : index + 1], *results]


def _start_of_turn(history: Sequence[Message], index: int, held: Collection[str]) -> int:
    """Where the turn of ``history[index]`` begins, or what is not ``held`` of it does."""
    while not _begins_a_turn(history, index) and history[index - 1].id not in held:
        index -= 1
    return index


def _begins_a_turn(history: Sequence[Message], index: int) -> bool:
    return not index or (_is_prompt(history[index]) and not _is_prompt(history[index - 1]))


def _is_prompt(message: Message) -> bool:
    if not isinstance(message, UserMessage) or is_sent_by_tool(message):
        return False
    return not isinstance((message.metadata or {}).get(Delivery.KEY), Delivery)


def _calls(message: Message) -> Sequence[ToolCall]:
    return (message.tool_calls or ()) if isinstance(message, AssistantMessage) else ()


def _made(messages: Iterable[Message]) -> set[str]:
    return {call.id for message in messages for call in _calls(message)}


def _results(messages: Sequence[Message], calls: Collection[str]) -> list[ToolMessage]:
    return [m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id in calls]


__all__ = ["with_paired_results"]
