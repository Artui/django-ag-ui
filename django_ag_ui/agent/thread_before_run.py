from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from hashlib import sha256
from itertools import accumulate
from typing import Any

from ag_ui.core import Message
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.without_file_activities import without_file_activities
from django_ag_ui.constants import THREAD_BEFORE_RUN_EVENT
from django_ag_ui.persistence.utils import messages_to_jsonable


class ThreadBeforeRun:
    """The run log entry that keeps the thread a run began on, for its replay to open with."""

    @staticmethod
    def entry(messages: Sequence[Message]) -> dict[str, Any]:
        """``messages`` without inline bytes; one that lost some is named, with its digest."""
        kept: list[dict[str, Any]] = []
        cut: dict[str, str] = {}
        for message in messages:
            [whole] = messages_to_jsonable([message])
            bare = without_file_activities(strip_binary_content([message]), (FILE_ACTIVITY_TYPE,))
            if bare == [message]:
                kept.append(whole)
                continue
            cut[message.id] = _digest(whole)
            kept += messages_to_jsonable(bare) or [{"id": message.id}]
        value = {"messages": kept, "cut": cut}
        return {"type": "CUSTOM", "name": THREAD_BEFORE_RUN_EVENT, "value": value}

    @staticmethod
    def is_entry(event: dict[str, Any]) -> bool:
        return event.get("type") == "CUSTOM" and event.get("name") == THREAD_BEFORE_RUN_EVENT

    @classmethod
    def read(
        cls,
        log: Sequence[RunLogEntry],
        stored: Sequence[dict[str, Any]] | None,
        *,
        ended: bool,
    ) -> list[dict[str, Any]] | None:
        """The thread ``log`` keeps, as ``stored`` has it once ``ended``; ``None``: go by that."""
        value = next((e.event["value"] for e in log if cls.is_entry(e.event)), None)
        if value is None or (ended and stored is None):
            return None
        row = {_key(m): m for m in stored or ()}
        whole = {k: row[k] for k, digest in value["cut"].items() if _digest(row.get(k)) == digest}
        thread = [whole.get(m["id"], m) for m in value["messages"]]
        left = _as_left(thread, row, [e.event for e in log]) if ended else thread
        return None if left is None else [m for m in left if "role" in m]


def _as_left(
    thread: Sequence[dict[str, Any]],
    row: Mapping[Any, dict[str, Any]],
    events: Sequence[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    """``thread`` as ``row`` left it; ``None`` where that holds a message new to it and the run."""
    started = next((e.get("input") for e in events if e.get("type") == "RUN_STARTED"), None) or {}
    turn = {m.get("id") for m in started.get("messages") or ()}
    named = {e.get(key) for e in events for key in ("messageId", "parentMessageId")}
    called = {e.get("toolCallId") for e in events if e.get("type") == "TOOL_CALL_START"}
    known = {m["id"] for m in thread} | turn | named | called
    if any(k not in known and not _is_unsaved(m) for k, m in row.items()):
        return None
    messages: list[dict[str, Any]] = []
    gone: list[bool | None] = []
    for message in thread:
        message_id = message["id"]
        calls = {c["id"] for c in message.get("toolCalls") or ()}
        if message_id in named or calls & called:
            messages.append(message)
        else:
            messages.append(row.get(message_id, message))
        kept = calls & called or any(message_id in ids for ids in (named, row, turn))
        gone.append(False if kept else None if row and _is_unsaved(message) else True)
    return [
        message
        for message, led, leads in zip(
            messages, accumulate(gone, _latest), _led_to(messages, gone), strict=True
        )
        if not (led if leads is None or message.get("role") != "reasoning" else leads)
    ]


def _led_to(messages: Sequence[dict[str, Any]], gone: Sequence[bool | None]) -> list[bool | None]:
    """For each message, whether what it led to went: the next one decided, short of a prompt."""
    led_to: list[bool | None] = []
    after: bool | None = None
    for message, now in zip(reversed(messages), reversed(gone), strict=True):
        after = None if message.get("role") == "user" else _latest(after, now)
        led_to.append(after)
    return led_to[::-1]


def _key(message: dict[str, Any]) -> str | int:
    """Its id; one added without an id gets a key of its own, so that it counts as new."""
    return id(message) if message.get("id") is None else message["id"]


def _latest(last: bool | None, now: bool | None) -> bool | None:
    """What a row may lack goes with a neighbour: a drawing the last, a thought what it led to."""
    return last if now is None else now


def _is_unsaved(message: dict[str, Any]) -> bool:
    """Whether a row may lack ``message`` with nobody having removed it."""
    subagents = message.get("subagentRunId") is not None
    return subagents or message.get("role") in ("activity", "reasoning")


def _digest(message: dict[str, Any] | None) -> str:
    return sha256(json.dumps(message, sort_keys=True).encode()).hexdigest()


__all__ = ["ThreadBeforeRun"]
