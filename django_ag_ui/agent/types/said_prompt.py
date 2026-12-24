from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SaidPrompt:
    """What a message says as the user, and what tells whether it copies a stored one."""

    id: str
    text: str
    # What names each file it shows, or ``None`` where a dump may have lost some.
    files: frozenset[str] | None = None
    # Whether a compaction may have cut the text.
    shortened: bool = True


__all__ = ["SaidPrompt"]
