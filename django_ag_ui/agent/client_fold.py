from __future__ import annotations

from collections.abc import Sequence
from contextlib import suppress
from typing import Any


class ClientFold:
    """The messages a client holds as a run's events reach it: their ids, roles, calls and order."""

    def __init__(self, prior: Sequence[dict[str, Any]]) -> None:
        self.messages: list[dict[str, Any]] = list(prior)
        # Whose each of ``prior`` is, activities apart: a client refuses another agent's event.
        self._owners = {
            (m["role"] == "activity", m.get("id")): m.get("subagentRunId") for m in self.messages
        }
        self._callers = {
            c.get("id"): m.get("subagentRunId")
            for m in self.messages
            for c in m.get("toolCalls") or ()
        }
        self._ids = {m.get("id") for m in self.messages}
        self._calls = {*self._callers}
        self.made: set[Any] = set()
        self.late: list[dict[str, Any]] = []
        """Results a page gave after the run ended, which a replay sends ahead of its end."""

    def add(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "TEXT_MESSAGE_START":
            self._message(event.get("role") or "assistant", event)
        elif kind == "REASONING_MESSAGE_START":
            self._message("reasoning", event)
        elif kind == "TOOL_CALL_START":
            self._start_call(event)
        elif kind == "TOOL_CALL_RESULT":
            self._result(event)
        elif kind == "ACTIVITY_SNAPSHOT":
            # The client shrugs off a drawing it cannot use.
            with suppress(KeyError, TypeError):
                self._draw(event)

    def sent(self, event: dict[str, Any]) -> dict[str, Any]:
        """``event``, added, less the parent or the agent that a client would refuse it for."""
        kind, agent = str(event.get("type")), event.get("subagentRunId")
        call, parent = event.get("toolCallId"), event.get("parentMessageId")
        owner, dropped = agent, {"subagentRunId"}
        if kind == "TOOL_CALL_START":
            held = self.held(parent)
            if held and held["role"] != "assistant":
                event = {k: v for k, v in event.items() if k != "parentMessageId"}
                parent = None
            if call in self._callers:
                owner, dropped = self._callers[call], {"subagentRunId", "parentMessageId"}
            elif (False, parent) in self._owners:
                owner = self._owners[False, parent]
            self._callers.setdefault(call, owner)
        elif kind in ("TOOL_CALL_ARGS", "TOOL_CALL_END"):
            owner = self._callers.get(call, agent)
        elif kind.startswith(("TEXT_", "REASONING_")) or kind == "ACTIVITY_DELTA":
            named = kind == "ACTIVITY_DELTA", event.get("messageId")
            owner = self._owners.get(named, agent)
        if owner != agent:
            event = {k: v for k, v in event.items() if k not in dropped}
        self.add(event)
        return event

    def held(self, message_id: Any) -> dict[str, Any] | None:
        at = self._at(message_id)
        return None if at is None else self.messages[at]

    @staticmethod
    def asks(message: dict[str, Any], call_id: str) -> bool:
        return any(c.get("id") == call_id for c in message.get("toolCalls") or ())

    def _message(self, role: str, event: dict[str, Any]) -> None:
        message_id = event["messageId"]
        self.made.add(message_id)
        if self._at(message_id) is None:
            named = {} if event.get("name") is None else {"name": event["name"]}
            self._append(_tag({"id": message_id, "role": role, "content": "", **named}, event))

    def _append(self, message: dict[str, Any]) -> None:
        self.made.add(message["id"])
        self._ids.add(message["id"])
        self.messages.append(message)

    def _start_call(self, event: dict[str, Any]) -> None:
        call_id, parent_id = event["toolCallId"], event.get("parentMessageId")
        if call_id in self._calls and any(self.asks(m, call_id) for m in self.messages):
            return
        at = None if parent_id is None else self._at(parent_id)
        if at is None or self.messages[at]["role"] != "assistant":
            fallback = call_id if at is not None or parent_id is None else parent_id
            self._append(_tag({"id": fallback, "role": "assistant", "toolCalls": []}, event))
            at = len(self.messages) - 1
        self._calls.add(call_id)
        function = {"name": event["toolCallName"], "arguments": ""}
        call = {"id": call_id, "type": "function", "function": function}
        parent = self.messages[at]
        self.messages[at] = {**parent, "toolCalls": [*(parent.get("toolCalls") or ()), call]}

    def _result(self, event: dict[str, Any]) -> None:
        message_id, call_id = event["messageId"], event["toolCallId"]
        message = {"id": message_id, "toolCallId": call_id, "role": event.get("role") or "tool"}
        message = _tag({**message, "content": event["content"]}, event)
        self.made.add(message_id)
        at = self._at(message_id)
        if at is not None and self.messages[at].get("toolCallId") == call_id:
            self.messages[at] = message
            return
        lands = _landing(self.messages, call_id) if call_id in self._calls else len(self.messages)
        self._ids.add(message_id)
        self.messages.insert(lands, message)

    def _draw(self, event: dict[str, Any]) -> None:
        message_id = event["messageId"]
        drawing = {"id": message_id, "role": "activity", "activityType": event["activityType"]}
        at = self._at(message_id)
        if at is None:
            self._append(_tag({**drawing, "content": event["content"]}, event))
        elif event.get("replace") is not False:
            self.messages[at] = _tag({**drawing, "content": event["content"]}, event)

    def _at(self, message_id: Any) -> int | None:
        # Most ids asked for are not held, and a scan for each is slow.
        if message_id not in self._ids:
            return None
        return next((i for i, m in enumerate(self.messages) if m.get("id") == message_id), None)


def _landing(messages: Sequence[dict[str, Any]], call_id: str) -> int:
    """Where the client puts a result: past the newest call it answers, and any results there."""
    asker, latest, answered = None, None, False
    for at in range(len(messages) - 1, -1, -1):
        message = messages[at]
        if message.get("toolCallId") == call_id:
            answered = True
        elif ClientFold.asks(message, call_id):
            latest = at if latest is None else latest
            if not answered:
                asker = at
                break
            answered = False
    asker = latest if asker is None else asker
    if asker is None:
        return len(messages)
    at = asker + 1
    while at < len(messages) and messages[at]["role"] in ("tool", "activity"):
        at += 1
    return at


def _tag(target: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """``target`` carrying ``event``'s subagent, as the client's reducer attributes it."""
    if event.get("subagentRunId") is not None:
        target["subagentRunId"] = event["subagentRunId"]
    return target


__all__ = ["ClientFold"]
