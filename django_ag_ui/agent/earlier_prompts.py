from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from typing import Any

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.enqueued_dump_adapter import EnqueuedDumpAdapter
from django_ag_ui.agent.every_copy import every_copy
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.under_sent_ids import under_sent_ids
from django_ag_ui.agent.without_server_files import without_server_files


async def earlier_prompts(
    steps: Any,
    history: Sequence[ModelMessage],
    lost: Collection[tuple[str, str]],
    *,
    queued: Callable[[str], Awaitable[Mapping[str, UserMessage]]],
    parent: str | None,
    saved_by: str | None,
) -> tuple[list[ModelMessage], dict[str, UserMessage]]:
    """What unsaved runs before one hold of ``lost``, and of it what they were ``queued`` with."""
    left = {*lost}.difference(*map(_whole, history))
    found: list[ModelMessage] = []
    sent: dict[str, UserMessage] = {}
    seen = {saved_by}
    while left and parent is not None and parent not in seen:
        seen.add(parent)
        asked = await queued(parent)
        sent |= {name: one for name, one in asked.items() if not left.isdisjoint(_named([one]))}
        left -= _named(asked.values())
        snapshot = await steps.latest_snapshot(run_id=parent)
        if snapshot is None:
            break
        held = [message for message in snapshot.messages if not left.isdisjoint(_whole(message))]
        found += held
        left = left.difference(*map(_whole, held))
        parent = snapshot.parent_run_id
    return found, sent


def _named(messages: Iterable[Message]) -> set[tuple[str, str]]:
    """What a log names each of ``messages`` by, where it leaves its files out."""
    return {*ThreadBeforeRun.entry([*messages])["value"]["cut"].items()}


def _whole(message: ModelMessage) -> set[tuple[str, str]]:
    dumped = EnqueuedDumpAdapter.dump_messages([message], preserve_file_data=True)
    shown = without_server_files([message], under_sent_ids(dumped))
    return _named(copy for copy, _ in every_copy(shown))


__all__ = ["earlier_prompts"]
