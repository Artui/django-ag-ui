from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Compaction:
    """One firing: how many messages it removed, and the run and step ``compact_history`` ran in."""

    before: int
    after: int
    step: tuple[str | None, int] | None = None

    @property
    def removed(self) -> int:
        return self.before - self.after


__all__ = ["Compaction"]
