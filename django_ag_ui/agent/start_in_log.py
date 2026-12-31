from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ag_ui.core import Message

from django_ag_ui.constants import NAMED_BY_SERVER_FIELD

_ASIDE = ("activity", "system", "developer")


def start_in_log(copy: Mapping[str, Any], sent: Sequence[Message]) -> tuple[str, ...]:
    """The first message ``sent`` to a run that resumed nothing, if ``copy`` has turns ahead."""
    ids = {message.id for message in sent}
    said = [m for m in copy["messages"] if m.get("role") not in _ASIDE and not _is_named(m)]
    at = next((n for n, m in enumerate(said) if m["id"] in ids), 0)
    return (said[at]["id"],) if at else ()


def _is_named(message: Mapping[str, Any]) -> bool:
    """Whether the server named ``message``: it stays whatever a client posts."""
    return (message.get("metadata") or {}).get(NAMED_BY_SERVER_FIELD) is True


__all__ = ["start_in_log"]
