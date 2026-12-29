from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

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
    parent: str | None,
    saved_by: str | None,
) -> list[ModelMessage]:
    """What unsaved runs before one hold of ``lost``; none is read if ``history`` has them all."""
    left = {*lost}.difference(*map(_whole, history))
    found: list[ModelMessage] = []
    seen = {saved_by}
    while left and parent is not None and parent not in seen:
        seen.add(parent)
        snapshot = await steps.latest_snapshot(run_id=parent)
        if snapshot is None:
            break
        held = [message for message in snapshot.messages if not left.isdisjoint(_whole(message))]
        found += held
        left = left.difference(*map(_whole, held))
        parent = snapshot.parent_run_id
    return found


def _whole(message: ModelMessage) -> set[tuple[str, str]]:
    """What a log names each prompt of ``message`` by, where it leaves its files out."""
    dumped = EnqueuedDumpAdapter.dump_messages([message], preserve_file_data=True)
    shown = without_server_files([message], under_sent_ids(dumped))
    copies = [copy for copy, _ in every_copy(shown)]
    return {*ThreadBeforeRun.entry(copies)["value"]["cut"].items()}


__all__ = ["earlier_prompts"]
