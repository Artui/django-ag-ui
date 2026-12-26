from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any

from django_spec_agents.persistence.types.run_log_entry import RunLogEntry

from django_ag_ui.agent.client_fold import ClientFold
from django_ag_ui.agent.messages_before_run import messages_before_run


def replay_head(
    log: Sequence[RunLogEntry],
    stored: Sequence[dict[str, Any]],
    thread: Sequence[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], ClientFold]:
    """What a replay of ``log`` opens with, ``thread`` ``None`` where it kept none, and its fold."""
    if thread is None:
        thread = messages_before_run(log, stored)
    events = [e.event for e in log[1:]]
    opening = _with_blanks(_less_doubled(_less_taken(thread, events), events), events)
    started = {k: v for k, v in log[0].event.items() if k != "input"}
    metadata = {"@ag-ui/client": {"authoritativeActivityTypes": None}}
    snapshot = {"type": "MESSAGES_SNAPSHOT", "messages": opening, "metadata": metadata}
    return [started, snapshot], ClientFold(opening)


def _less_taken(
    thread: Sequence[dict[str, Any]], events: Sequence[dict[str, Any]]
) -> Sequence[dict[str, Any]]:
    """``thread`` less each call whose id another agent takes, but for one the run answers first."""
    callers: dict[str, Any] = {}
    for event in reversed(events):
        if event.get("type") == "TOOL_CALL_START":
            callers[event["toolCallId"]] = event.get("subagentRunId")
        elif event.get("type") == "TOOL_CALL_RESULT":
            callers.pop(event["toolCallId"], None)
    held = {
        (message.get("subagentRunId"), call["id"])
        for message in thread
        for call in message.get("toolCalls") or ()
    }
    taken = {(agent, call) for agent, call in held if callers.get(call, agent) != agent}
    unasked = {call for _, call in taken} - {call for _, call in held - taken}
    kept = []
    for message in thread:
        agent, answered = message.get("subagentRunId"), message.get("toolCallId")
        calls = message.get("toolCalls") or []
        left = [call for call in calls if (agent, call["id"]) not in taken]
        if len(left) < len(calls):
            message = {k: v for k, v in message.items() if k != "toolCalls"}
            message |= {"toolCalls": left} if left else {}
            if not left and not message.get("content"):
                continue
        if (agent, answered) not in taken and answered not in unasked:
            kept.append(message)
    return kept


def _less_doubled(
    thread: Sequence[dict[str, Any]], events: Sequence[dict[str, Any]]
) -> Sequence[dict[str, Any]]:
    """``thread`` less a message drawn over whose id the run reuses: a client may hold both."""
    whole = _order(thread, events)
    ids = Counter(message_id for message_id, *_ in whole)
    drawn = {message_id for message_id, role, *_ in whole if role == "activity"}
    gone = {k for k in drawn if ids[k] > 1}
    kept = [m for m in thread if m["role"] == "activity" or m.get("id") not in gone]
    return kept if _order(kept, events) == whole else thread


def _with_blanks(
    thread: Sequence[dict[str, Any]], events: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """``thread`` and blanks up to a first thought, which a snapshot without one leaves held."""
    kinds = [e.get("type") for e in events]
    if "REASONING_MESSAGE_START" not in kinds or any(m["role"] == "reasoning" for m in thread):
        return [*thread]
    held, blanks = {m.get("id") for m in thread}, {}
    fold = ClientFold(thread)
    for event in events[: kinds.index("REASONING_MESSAGE_START") + 1]:
        fold.add(event)
        for made in fold.made - {*blanks}:
            blanks[made] = _blank(fold.held(made) or {}, event)
    whole = _order(thread, events)
    for left_out in ("tool", None):
        opening = [*thread]
        ids, place = [m.get("id") for m in opening], 0
        for message_id in (m.get("id") for m in fold.messages):
            if message_id not in ids and blanks[message_id]["role"] != left_out:
                opening.insert(place, blanks[message_id])
                ids.insert(place, message_id)
            place = ids.index(message_id) + 1 if message_id in ids else place
        if _moves(opening, held) or _disowned(opening, thread, events):
            continue
        if _order(opening, events) == whole:
            return opening
    return [*thread]


def _blank(message: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    if message["role"] == "activity":
        drawn = event.get("replace") is not False
        return {"id": message["id"], "role": "assistant", "content": ""} if drawn else message
    if "toolCalls" in message:
        # With no parent named, a call under its message's id would make another message.
        calls = [call for call in message["toolCalls"] if call["id"] == message["id"]]
        return {**message, "toolCalls": calls}
    return message


def _order(
    messages: Sequence[dict[str, Any]], events: Sequence[dict[str, Any]]
) -> list[tuple[Any, ...]]:
    """What ``events`` leave of ``messages``: each id with its role and its calls, in order."""
    fold = ClientFold(messages)
    for event in events:
        fold.add(event)
    return [
        (m.get("id"), m["role"], *(c["id"] for c in m.get("toolCalls") or ()))
        for m in fold.messages
    ]


def _moves(opening: Sequence[dict[str, Any]], held: set[Any]) -> bool:
    """Whether the client would move a blank answer to the call it finds elsewhere."""
    asked = {c["id"] for m in opening for c in m.get("toolCalls") or ()}
    spoke: dict[str, Any] = {}
    for message in opening:
        if message["role"] == "tool":
            call = message["toolCallId"]
            blank = message.get("id") not in held
            if blank and call in asked and not ClientFold.asks(spoke, call):
                return True
        elif message["role"] != "activity":
            spoke = message
    return False


def _disowned(
    opening: Sequence[dict[str, Any]],
    thread: Sequence[dict[str, Any]],
    events: Sequence[dict[str, Any]],
) -> bool:
    """Whether a blank costs an event its agent, for it names one that another agent makes."""

    def agents(messages: Sequence[dict[str, Any]]) -> list[Any]:
        fold = ClientFold(messages)
        return [fold.sent(event).get("subagentRunId") for event in events]

    return agents(opening) != agents(thread)


__all__ = ["replay_head"]
