from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from pydantic_ai.messages import ModelMessage
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.client_prompts_of import client_prompts_of


async def earlier_prompts(
    steps: Any,
    history: Sequence[ModelMessage],
    lost: Collection[str],
    *,
    parent: str | None,
    saved_by: str | None,
) -> list[ModelMessage]:
    """What unsaved runs before one hold of ``lost``; none is read if ``history`` has them all."""
    left = {*lost}.difference(*map(_prompts, history))
    found: list[ModelMessage] = []
    seen = {saved_by}
    while left and parent is not None and parent not in seen:
        seen.add(parent)
        snapshot = await steps.latest_snapshot(run_id=parent)
        if snapshot is None:
            break
        held = [message for message in snapshot.messages if not left.isdisjoint(_prompts(message))]
        found += held
        left = left.difference(*map(_prompts, held))
        parent = snapshot.parent_run_id
    return found


def _prompts(message: ModelMessage) -> set[str]:
    """The ids that ``message`` holds a prompt under."""
    named = {get_ui_message_id(message)}
    named |= {held.id for _, held in client_prompts_of(message) if held is not None}
    return {name for name in named if name}


__all__ = ["earlier_prompts"]
