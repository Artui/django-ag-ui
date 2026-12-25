from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from pydantic_ai.messages import ModelMessage, UserPromptPart

from django_ag_ui.agent.types.delivery import Delivery


def enqueued_parts(message: ModelMessage) -> list[tuple[str | None, list[Any]]]:
    """The parts of ``message`` in order, parted by the ``enqueue`` call its mark says made them."""
    mark = (message.metadata or {}).get(Delivery.KEY) or {}
    whole = next((name for name, prompts in mark.items() if prompts is None), None)
    if whole is not None:
        return [(whole, list(message.parts))]
    made = {datetime.fromisoformat(at): name for name, prompts in mark.items() for at in prompts}
    return _grouped(message.parts, made)


def _grouped(parts: Sequence[Any], made: dict[datetime, str]) -> list[tuple[str | None, list[Any]]]:
    groups: list[tuple[str | None, list[Any]]] = []
    for part in parts:
        name = made.get(part.timestamp) if isinstance(part, UserPromptPart) else None
        if groups and groups[-1][0] == name:
            groups[-1][1].append(part)
        else:
            groups.append((name, [part]))
    return groups


__all__ = ["enqueued_parts"]
