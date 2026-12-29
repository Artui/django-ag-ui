from __future__ import annotations

from collections.abc import Iterable
from typing import Any


class ClientThread:
    """The thread a client shows: what it held, then each event of the run it was sent."""

    def __init__(self, messages: Iterable[dict[str, Any]]) -> None:
        self.messages = [dict(message) for message in messages]

    def add(self, event: dict[str, Any]) -> None:
        kind, held = event["type"], {message["id"]: message for message in self.messages}
        named = event.get("messageId")
        if kind == "MESSAGES_SNAPSHOT":
            self.messages = [dict(message) for message in event["messages"]]
        elif kind == "TEXT_MESSAGE_CONTENT":
            held[named]["content"] = (held[named].get("content") or "") + event["delta"]
        elif kind == "TOOL_CALL_START":
            self._call(event, held.get(event.get("parentMessageId")))
        elif named in held:
            return
        elif kind == "TEXT_MESSAGE_START":
            role = event.get("role") or "assistant"
            self.messages.append({"id": named, "role": role, "content": ""})
        elif kind == "TOOL_CALL_RESULT":
            result = {"toolCallId": event["toolCallId"], "content": event["content"]}
            self.messages.append({"id": named, "role": "tool", **result})

    def _call(self, event: dict[str, Any], parent: dict[str, Any] | None) -> None:
        function = {"name": event["toolCallName"], "arguments": "{}"}
        call = {"id": event["toolCallId"], "type": "function", "function": function}
        calls = [held for message in self.messages for held in message.get("toolCalls") or ()]
        if any(held["id"] == call["id"] for held in calls):
            return
        if parent is not None and parent["role"] == "assistant":
            parent["toolCalls"] = [*(parent.get("toolCalls") or ()), call]
            return
        name = event.get("parentMessageId") or event["toolCallId"]
        self.messages.append({"id": name, "role": "assistant", "toolCalls": [call]})


__all__ = ["ClientThread"]
