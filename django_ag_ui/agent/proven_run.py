from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence

from ag_ui.core import AssistantMessage, Message, ToolMessage, UserMessage

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.placed_run import placed_run
from django_ag_ui.agent.types.said_prompt import SaidPrompt


def proven_run(
    run: Sequence[Message],
    row: Sequence[Message],
    *,
    earlier: Sequence[Message],
    prompts: Mapping[str, SaidPrompt],
    posted: Collection[str],
) -> tuple[list[Message], list[Message] | None]:
    """``placed_run``, where an id or a prompt ``posted`` to the run tells the turn it is in."""
    kept, added = placed_run(run, row, earlier=earlier, prompts=prompts)
    if added is not None or not set(_ids(run)).isdisjoint(_ids(row)):
        return kept, added
    places = {message.id: place for place, message in enumerate(row)}
    held = {index: places[m.id] for index, m in enumerate(kept) if m.id in places}
    asked = [m.id for m in row[: max(held.values(), default=0)] if _is_posted(m)]
    if asked and asked[-1] in posted:
        return kept, None
    return [], kept[max(held, default=-1) + 1 :]


def _ids(messages: Sequence[Message]) -> Iterator[str]:
    """The ids a message keeps from its run to the row: a prompt's, a call's and a result's."""
    for message in messages:
        if isinstance(message, UserMessage):
            yield message.id
        elif isinstance(message, ToolMessage):
            yield message.tool_call_id
        elif isinstance(message, AssistantMessage):
            yield from (call.id for call in message.tool_calls or ())


def _is_posted(message: Message) -> bool:
    return isinstance(message, UserMessage) and not is_sent_by_tool(message)


__all__ = ["proven_run"]
