from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from ag_ui.core import ActivityMessage, AssistantMessage, Message, ReasoningMessage, ToolMessage

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool


def in_shown_order(stored: Sequence[Message], posted: Sequence[Message]) -> list[Message]:
    """``stored`` as a client orders answers, less one it shows under an earlier call of its id."""
    sent = {message.id for message in stored if is_sent_by_tool(message)}
    known = {message.id for message in stored}
    said = [m for m in posted if not isinstance(m, ActivityMessage)]
    said = [m for m in said if m.id in known or not isinstance(m, ReasoningMessage)]
    asks = Counter(
        call.id for m in stored if isinstance(m, AssistantMessage) for call in m.tool_calls or ()
    )
    under = {m.id: turn[0].id for turn in _turns(said, sent) for m in turn}
    moved = {
        message.id
        for turn in _turns(stored, sent)
        for message in turn
        if isinstance(message, ToolMessage)
        and asks[message.tool_call_id] > 1
        and under.get(message.id, turn[0].id) != turn[0].id
    }
    shown = {turn[0].id: turn for turn in _turns([m for m in said if m.id not in moved], sent)}
    out: list[Message] = []
    for turn in _turns([m for m in stored if m.id not in moved], sent):
        theirs = shown.get(turn[0].id, turn)
        out += theirs if _ids(theirs) == _ids(turn) else turn
    return out


def _turns(messages: Sequence[Message], sent: set[str]) -> list[list[Message]]:
    """``messages`` parted so that each part opens with one that is no answer, nor in ``sent``."""
    turns: list[list[Message]] = []
    for message in messages:
        if turns and (isinstance(message, ToolMessage) or message.id in sent):
            turns[-1].append(message)
        else:
            turns.append([message])
    return turns


def _ids(messages: Sequence[Message]) -> list[str]:
    return sorted(message.id for message in messages)


__all__ = ["in_shown_order"]
