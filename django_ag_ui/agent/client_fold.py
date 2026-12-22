from __future__ import annotations

import json
from collections.abc import Sequence
from contextlib import suppress
from copy import deepcopy
from typing import Any

from django_ag_ui.agent.apply_json_patch import apply_json_patch

# Events that change what a message holds, never an id or a role.
_ID_FREE = frozenset(
    {
        "TEXT_MESSAGE_CONTENT",
        "REASONING_MESSAGE_CONTENT",
        "TOOL_CALL_ARGS",
        "TEXT_MESSAGE_END",
        "REASONING_MESSAGE_END",
        "ACTIVITY_DELTA",
        "REASONING_ENCRYPTED_VALUE",
    }
)
# What an activity event may raise on input the client would shrug off.
_REFUSED = (RecursionError, KeyError, TypeError, ValueError)

# Each opener the verifier tracks, the field naming its entity, and what closes it.
_OPENERS = {
    "TEXT_MESSAGE_START": ("messageId", ("TEXT_MESSAGE_END",)),
    "TOOL_CALL_START": ("toolCallId", ("TOOL_CALL_END",)),
    "REASONING_START": ("messageId", ("REASONING_END",)),
    "REASONING_MESSAGE_START": ("messageId", ("REASONING_MESSAGE_END",)),
    "SUBAGENT_STARTED": ("subagentRunId", ("SUBAGENT_FINISHED", "SUBAGENT_ERROR")),
    "STEP_STARTED": ("stepName", ("STEP_FINISHED",)),
}
_CLOSERS = {closer: opener for opener, (_, closers) in _OPENERS.items() for closer in closers}


class ClientFold:
    """The client reducer's view of a run's events over the messages held before it."""

    def __init__(self, prior: Sequence[dict[str, Any]], *, ids_only: bool = False) -> None:
        self._ids_only = ids_only
        self.messages: list[dict[str, Any]] = list(prior)
        # Every message and call id that may be held, so that a miss costs no scan.
        self._ids = {m.get("id") for m in self.messages}
        self._calls = {c.get("id") for m in self.messages for c in m.get("toolCalls") or ()}
        self.made: set[Any] = set()
        self._open: dict[tuple[Any, Any], tuple[int, dict[str, Any]]] = {}
        self._seen = 0
        self._holders: dict[Any, Any] = {}
        self._restarted: set[Any] = set()
        self._erased: dict[Any, tuple[int, dict[str, Any]]] = {}

    def add(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        self._seen += 1
        if kind in _OPENERS:
            self._open[(kind, _key(kind, event))] = (self._seen, event)
        elif kind in _CLOSERS:
            opener = _CLOSERS[kind]
            self._open.pop((opener, _key(opener, event)), None)
        self._reduce(kind, event)

    def open_calls(self) -> set[Any]:
        return {e["toolCallId"] for _, e in self._open.values() if e["type"] == "TOOL_CALL_START"}

    def needed(self) -> set[Any]:
        """Ids of the messages an open call would land in: its holder, or one erased under it."""
        opened = self.open_calls()
        return {m.get("id") for m in self.messages if any(self.asks(m, k) for k in opened)} | {
            *self._redrawn()
        }

    def unerased(self) -> list[dict[str, Any]]:
        """The messages, each one erased under an open call as it was, blank, for the call."""
        redrawn = self._redrawn()
        return [
            _blank_under(m, self._erased[m["id"]][1]) if m.get("id") in redrawn else m
            for m in self.messages
        ]

    def reopened(self) -> list[dict[str, Any]]:
        """Each open entity's opener in log order, a call's with its arguments, erasures redrawn."""
        out: list[tuple[int, dict[str, Any]]] = []
        for seen, event in self._open.values():
            out.append((seen, event))
            if event["type"] == "TOOL_CALL_START":
                args = self._call(event["toolCallId"])["function"]["arguments"]
                if args and event["toolCallId"] not in self._restarted:
                    out.append((seen, _args(event, args)))
        out += [(self._erased[k][0], _redraw(self.held(k) or {})) for k in self._redrawn()]
        return [event for _, event in sorted(out, key=lambda opened: opened[0])]

    @staticmethod
    def asks(message: dict[str, Any], call_id: str) -> bool:
        return any(c.get("id") == call_id for c in message.get("toolCalls") or ())

    @staticmethod
    def call_events(message: dict[str, Any], call: dict[str, Any]) -> list[dict[str, Any]]:
        """The events that add ``call`` to the ``message`` the client holds."""
        call_id, function = call["id"], call["function"]
        start = {"type": "TOOL_CALL_START", "toolCallId": call_id, "toolCallName": function["name"]}
        start = _carry(_tag({**start, "parentMessageId": message["id"]}, message), call)
        args = [_args(start, function["arguments"])] if function["arguments"] else []
        events = [start, *args, {"type": "TOOL_CALL_END", "toolCallId": call_id}]
        if "encryptedValue" in call:
            sealed = {"type": "REASONING_ENCRYPTED_VALUE", "subtype": "tool-call"}
            events.append({**sealed, "entityId": call_id, "encryptedValue": call["encryptedValue"]})
        return events

    @staticmethod
    def result_events(message: dict[str, Any]) -> list[dict[str, Any]]:
        """The events that put the answer ``message`` where the client keeps one to its call."""
        fields = {k: v for k, v in message.items() if k not in ("id", "encryptedValue")}
        events = [{"type": "TOOL_CALL_RESULT", "messageId": message["id"], **fields}]
        if "encryptedValue" in message:
            sealed = {"type": "REASONING_ENCRYPTED_VALUE", "subtype": "message"}
            value = {"entityId": message["id"], "encryptedValue": message["encryptedValue"]}
            events.append({**sealed, **value})
        return events

    def _redrawn(self) -> list[Any]:
        """Each message a drawing erased while a call in it was open."""
        out = {}
        for seen, event in self._open.values():
            holder = self._holders.get(event.get("toolCallId"))
            if self._erased.get(holder, (0, {}))[0] > seen:
                out[holder] = None
        return [*out]

    def _reduce(self, kind: Any, event: dict[str, Any]) -> None:
        if self._ids_only and kind in _ID_FREE:
            return
        if kind == "TEXT_MESSAGE_START":
            self._message(event["messageId"], event.get("role") or "assistant", event)
        elif kind == "TEXT_MESSAGE_CONTENT" or kind == "REASONING_MESSAGE_CONTENT":
            message = self._by_id(event["messageId"])
            message["content"] = (message.get("content") or "") + event["delta"]
        elif kind == "REASONING_MESSAGE_START":
            self._message(event["messageId"], "reasoning", event)
        elif kind == "TOOL_CALL_START":
            self._start_call(event)
        elif kind == "TOOL_CALL_ARGS":
            call = self._call(event["toolCallId"])["function"]
            if event["toolCallId"] in self._restarted:
                self._restarted.remove(event["toolCallId"])
                call["arguments"] = ""
            call["arguments"] += event["delta"]
        elif kind == "TEXT_MESSAGE_END" or kind == "REASONING_MESSAGE_END":
            _carry(self._by_id(event["messageId"]), event)
        elif kind == "TOOL_CALL_RESULT":
            self._result(event)
        elif kind == "REASONING_ENCRYPTED_VALUE":
            self._encrypted(event)
        elif kind == "ACTIVITY_SNAPSHOT":
            with suppress(*_REFUSED):
                self._snapshot(event)
        elif kind == "ACTIVITY_DELTA":
            with suppress(*_REFUSED):
                self._delta(event)

    def _message(self, message_id: str, role: str, event: dict[str, Any]) -> None:
        at = self._at(message_id)
        if at is not None:
            held = self._editable(at)
            self.made.add(message_id)
            if held["role"] != "activity":
                _carry(held, event)
            return
        named = {} if event.get("name") is None else {"name": event["name"]}
        message = _tag({"id": message_id, "role": role, "content": "", **named}, event)
        self._append(_carry(message, event))

    def _append(self, message: dict[str, Any]) -> None:
        self.made.add(message["id"])
        self._ids.add(message["id"])
        self.messages.append(message)

    def _start_call(self, event: dict[str, Any]) -> None:
        call_id, parent_id = event["toolCallId"], event.get("parentMessageId")
        at = self._holder(call_id)
        if at is not None:
            self._restarted.add(call_id)
            self._holders[call_id] = self.messages[at].get("id")
            call = _carry(self._call(call_id), event)
            call["function"]["name"] = event["toolCallName"]
            return
        at = None if parent_id is None else self._at(parent_id)
        if at is None or self.messages[at]["role"] != "assistant":
            fallback = call_id if at is not None or parent_id is None else parent_id
            self._append(_tag({"id": fallback, "role": "assistant", "toolCalls": []}, event))
            at = len(self.messages) - 1
        parent = self._editable(at)
        self._calls.add(call_id)
        self._holders[call_id] = parent["id"]
        call = {"id": call_id, "type": "function"}
        call["function"] = {"name": event["toolCallName"], "arguments": ""}
        parent["toolCalls"] = [*(parent.get("toolCalls") or ()), _carry(call, event)]

    def _result(self, event: dict[str, Any]) -> None:
        message = {
            "id": event["messageId"],
            "toolCallId": event["toolCallId"],
            "role": event.get("role") or "tool",
            "content": event["content"],
        }
        self.made.add(message["id"])
        at = self._at(message["id"])
        if at is not None and self.messages[at].get("toolCallId") == event["toolCallId"]:
            kept = {k: v for k, v in self.messages[at].items() if k != "subagentRunId"}
            self.messages[at] = _carry(_tag({**kept, **message}, event), event)
            return
        asked = event["toolCallId"] in self._calls
        at = _landing(self.messages, event["toolCallId"]) if asked else len(self.messages)
        self._ids.add(message["id"])
        self.messages.insert(at, _carry(_tag(message, event), event))

    def _encrypted(self, event: dict[str, Any]) -> None:
        """Keep an opaque value on the call or message it names, as the client's reducer does."""
        entity_id = event["entityId"]
        if event["subtype"] == "tool-call":
            self._call(entity_id)["encryptedValue"] = event["encryptedValue"]
            return
        at = self._at(entity_id)
        if at is not None and self.messages[at]["role"] != "activity":
            self._editable(at)["encryptedValue"] = event["encryptedValue"]

    def held(self, message_id: str) -> dict[str, Any] | None:
        at = self._at(message_id)
        return None if at is None else self.messages[at]

    def _at(self, message_id: str) -> int | None:
        if message_id not in self._ids:
            return None
        return next((i for i, m in enumerate(self.messages) if m.get("id") == message_id), None)

    def _put(self, message: dict[str, Any]) -> None:
        """Keep ``message`` where its id sits, else last, if encodable."""
        json.dumps({"messages": [message]})
        at = self._at(message["id"])
        if at is not None:
            self.messages[at] = message
        else:
            self._append(message)

    def _snapshot(self, event: dict[str, Any]) -> None:
        held = self.held(event["messageId"])
        replace = event.get("replace") is not False
        existing = held if held is not None and held.get("role") == "activity" else None
        if existing is not None and not replace:
            message = {**existing}
        elif held is None or replace:
            kept = {} if existing is None else existing
            base = {k: v for k, v in kept.items() if k != "subagentRunId"}
            new = {
                "id": event["messageId"],
                "role": "activity",
                "activityType": event["activityType"],
            }
            message = _tag({**base, **new, "content": event["content"]}, event)
        else:
            return
        if held is not None and existing is None:
            self._erased.setdefault(event["messageId"], (self._seen, held))
        self._put(_carry(message, event))

    def _delta(self, event: dict[str, Any]) -> None:
        held = self.held(event["messageId"])
        if held is None or held.get("role") != "activity":
            return
        message = _carry({**held}, event)
        content = {} if held.get("content") is None else held["content"]
        patch = [] if event.get("patch") is None else event["patch"]
        with suppress(*_REFUSED):
            patched, activity_type = apply_json_patch(content, patch), event["activityType"]
            message["content"], message["activityType"] = patched, activity_type
        self._put(message)

    def _by_id(self, message_id: str) -> dict[str, Any]:
        """The message text goes to: a throwaway for an activity, whose text the client ignores."""
        message = next(m for m in self.messages if m.get("id") == message_id)
        return {"content": ""} if message["role"] == "activity" else message

    def _call(self, call_id: str) -> dict[str, Any]:
        """The call arguments go to: a throwaway once an activity has replaced its message."""
        at = self._holder(call_id)
        if at is None:
            return {"function": {"arguments": ""}}
        return next(c for c in self._editable(at)["toolCalls"] if c.get("id") == call_id)

    def _holder(self, call_id: str) -> int | None:
        if call_id not in self._calls:
            return None
        return next((i for i, m in enumerate(self.messages) if self.asks(m, call_id)), None)

    def _editable(self, at: int) -> dict[str, Any]:
        """The message at ``at``, copied first when it is a stored one."""
        message = self.messages[at]
        if message.get("id") not in self.made:
            message = self.messages[at] = deepcopy(message)
        return message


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


def _blank_under(drawing: dict[str, Any], under: dict[str, Any]) -> dict[str, Any]:
    """``under``, erased by ``drawing``, blank but for its owner and a call under its own id."""
    own = [
        {**c, "function": {**c["function"], "arguments": ""}}
        for c in under.get("toolCalls") or ()
        if c["id"] == drawing["id"]
    ]
    blank = _tag({"id": drawing["id"], "role": "assistant", "content": ""}, under)
    return {**blank, "toolCalls": own} if own else blank


def _redraw(message: dict[str, Any]) -> dict[str, Any]:
    """The event that draws ``message`` again, whole, over what the client holds under its id."""
    keys = ("messageId", "activityType", "content", "metadata", "subagentRunId")
    values = (message.get("id"), message.get("activityType"), message.get("content"))
    values += (message.get("metadata"), message.get("subagentRunId"))
    event = {k: v for k, v in zip(keys, values, strict=True) if v is not None}
    return {"type": "ACTIVITY_SNAPSHOT", **event}


def _key(opener: str, event: dict[str, Any]) -> Any:
    """What the verifier keys an entity by; a step is per owner, so its owner joins the name."""
    name = event[_OPENERS[opener][0]]
    return (event.get("subagentRunId"), name) if opener == "STEP_STARTED" else name


def _args(start: dict[str, Any], args: str) -> dict[str, Any]:
    return _tag({"type": "TOOL_CALL_ARGS", "toolCallId": start["toolCallId"], "delta": args}, start)


def _tag(target: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """``target`` carrying ``event``'s subagent, as the client's reducer attributes it."""
    if event.get("subagentRunId") is not None:
        target["subagentRunId"] = event["subagentRunId"]
    return target


def _carry(target: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """``target`` with ``event``'s metadata merged in key by key, as the client's reducer does."""
    if event.get("metadata") is not None:
        target["metadata"] = {**(target.get("metadata") or {}), **event["metadata"]}
    return target


__all__ = ["ClientFold"]
