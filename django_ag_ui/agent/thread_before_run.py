from __future__ import annotations

import json
from collections.abc import Sequence
from hashlib import sha256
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
    def is_entry(event: Any) -> bool:
        return (
            isinstance(event, dict)
            and event.get("type") == "CUSTOM"
            and event.get("name") == THREAD_BEFORE_RUN_EVENT
        )

    @classmethod
    def read(
        cls, log: Sequence[RunLogEntry], stored: Sequence[dict[str, Any]]
    ) -> list[dict[str, Any]] | None:
        """The thread ``log`` keeps, its files from ``stored``; ``None`` if it keeps none."""
        value = next((e.event["value"] for e in log if cls.is_entry(e.event)), None)
        if value is None:
            return None
        whole = {m.get("id"): m for m in stored if m.get("id") in value["cut"]}
        whole = {k: m for k, m in whole.items() if _digest(m) == value["cut"][k]}
        thread = [whole.get(m["id"], m) for m in value["messages"]]
        return [m for m in thread if "role" in m]


def _digest(message: dict[str, Any]) -> str:
    return sha256(json.dumps(message, sort_keys=True).encode()).hexdigest()


__all__ = ["ThreadBeforeRun"]
