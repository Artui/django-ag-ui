from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.types.delivery import Delivery


def enqueued_parts(message: ModelMessage) -> list[tuple[str | None, list[Any]]]:
    """``message``'s parts by the ``enqueue`` call its mark names, a twice-named one in turn."""
    mark = (message.metadata or {}).get(Delivery.KEY) or {}
    whole = next((name for name, told in mark.items() if told is None), None)
    if whole is not None:
        return [(whole, list(message.parts))]
    made: dict[str, list[str]] = {}
    for name, told in mark.items():
        for one in told:
            made.setdefault(one, []).append(name)
    return _grouped(message.parts, made)


def _grouped(
    parts: Sequence[Any], made: dict[str, list[str]]
) -> list[tuple[str | None, list[Any]]]:
    groups: list[tuple[str | None, list[Any]]] = []
    for part in parts:
        names = made.get(Delivery.told(part))
        name = names.pop(0) if names else None
        if groups and groups[-1][0] == name:
            groups[-1][1].append(part)
        else:
            groups.append((name, [part]))
    return groups


__all__ = ["enqueued_parts"]
