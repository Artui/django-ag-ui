from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message

from django_ag_ui.persistence.types.host_change import HostChange


def changes_since(
    changes: Sequence[HostChange], thread: Sequence[Message], first: int, starts: Collection[str]
) -> list[HostChange]:
    """The ``changes`` a host made in ``thread`` from ``first`` on, where the model reads it."""
    if not first:
        return [*changes]
    held = {message.id: at for at, message in enumerate(thread)}
    return [change for change in changes if not _is_ahead(change.id, changes, held, first, starts)]


def _is_ahead(
    name: str,
    changes: Sequence[HostChange],
    held: dict[str, int],
    first: int,
    starts: Collection[str],
) -> bool:
    """A message that was taken out stood where the prompt of its turn stands, or stood."""
    turns = {change.id: change.after for change in changes}
    at: str | None = name
    while at is not None and at not in held:
        if at in starts:
            return False
        at = turns.pop(at, None)
    return at is None or held[at] < first


__all__ = ["changes_since"]
