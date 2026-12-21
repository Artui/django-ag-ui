from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MentionMatch:
    """One thing a person may mention, as a source's ``search`` offers it."""

    id: str
    """What names it within its ``kind``; a string, so convert a primary key."""

    kind: str
    """One of the source's ``kinds``."""

    label: str
    """What the menu shows, and what the message then says after the trigger."""

    description: str | None = None
    """A second line for the menu, or ``None`` for none."""


__all__ = ["MentionMatch"]
