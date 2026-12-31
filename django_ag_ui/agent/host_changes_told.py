from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai.messages import ModelMessage

from django_ag_ui.persistence.types.host_change import HostChange


def host_changes_told(history: Sequence[ModelMessage]) -> dict[str, str | None]:
    """What a host changed that ``history`` follows already: the digest it has for each id."""
    for message in reversed(history):
        if (told := (message.metadata or {}).get(HostChange.KEY)) is not None:
            return dict(told)
    return {}


__all__ = ["host_changes_told"]
