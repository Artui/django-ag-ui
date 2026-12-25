from __future__ import annotations

from collections.abc import Iterable, Sequence

from ag_ui.core import ActivityMessage, AssistantMessage, Message, RunAgentInput, ToolMessage
from pydantic import ValidationError

from django_ag_ui.agent.without_subagent_messages import without_subagent_messages
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from django_ag_ui.persistence.utils import messages_from_jsonable


def uncalled_results(run_input: RunAgentInput, *, resumes: bool) -> list[str]:
    """Calls whose result cannot load; a resume may leave a call out, but not post it late."""
    messages = without_subagent_messages(run_input).messages
    ahead = _ahead(messages)
    if resumes:
        made = {call for message in messages for call in _calls(message)}
        ahead = [call for call in ahead if call in made]
    delivered = [call for message in messages for call in _ahead(_delivery(message))]
    return list(dict.fromkeys([*ahead, *delivered]))


def _ahead(messages: Iterable[Message]) -> list[str]:
    """The calls whose result comes ahead of them in ``messages``, or without them."""
    made: set[str] = set()
    ahead: list[str] = []
    for message in messages:
        made.update(_calls(message))
        if isinstance(message, ToolMessage) and message.tool_call_id not in made:
            ahead.append(message.tool_call_id)
    return ahead


def _calls(message: Message) -> list[str]:
    calls = message.tool_calls if isinstance(message, AssistantMessage) else None
    return [call.id for call in calls or ()]


def _delivery(message: Message) -> Sequence[Message]:
    """The messages a tool enqueued, which load as a history of their own; none if malformed."""
    if not isinstance(message, ActivityMessage):
        return []
    if message.activity_type != ENQUEUED_MESSAGES_ACTIVITY_TYPE:
        return []
    try:
        return messages_from_jsonable(message.content.get("messages"))
    except ValidationError:
        return []


__all__ = ["uncalled_results"]
