from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any


@dataclass(frozen=True)
class SavedRunMark:
    """Which run stored a thread, and whether that was at its start."""

    run_id: str
    last: str | None = None
    began: bool = False
    asked: tuple[str, ...] = ()
    """The prompts of runs that never ended, which the model may be sent anew."""
    is_last: bool = True
    """Whether the thread still ends where the run left it."""

    @classmethod
    def of(cls, content: Mapping[str, Any]) -> SavedRunMark:
        asked = tuple(content.get("asked") or ())
        began = bool(content.get("began"))
        return cls(str(content.get("run")), content.get("last"), began, asked)

    def on(self, last: str | None) -> SavedRunMark:
        return replace(self, is_last=self.began or last == self.last)

    def content(self) -> dict[str, Any]:
        whole = {"run": self.run_id, "last": self.last}
        return {**whole, "began": True, "asked": [*self.asked]} if self.began else whole


__all__ = ["SavedRunMark"]
