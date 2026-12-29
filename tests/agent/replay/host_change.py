from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class HostChange:
    """A save by the host's own code, between two runs, of a thread it changed."""

    kind: Literal["add", "reword", "delete"]
    # The id of a prompt, or the text of an answer.
    target: str
    # Whether an added prompt goes after the target, not ahead of it.
    after: bool = False

    def __str__(self) -> str:
        where = ("after " if self.after else "ahead of ") * (self.kind == "add")
        return f"{self.kind} {where}{self.target}"

    def apply(self, thread: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
        """``thread`` with the change made, or ``None`` where it does not hold the target."""
        at = next((i for i, message in enumerate(thread) if self._is_target(message)), None)
        if at is None:
            return None
        if self.kind == "delete":
            return [*thread[:at], *thread[at + 1 :]]
        if self.kind == "reword":
            return [*thread[:at], {**thread[at], "content": self._reworded}, *thread[at + 1 :]]
        added = {"id": "host", "role": "user", "content": "host", "metadata": {"m": "host"}}
        at += self.after
        return [*thread[:at], added, *thread[at:]]

    def holds(self, thread: list[dict[str, Any]]) -> bool:
        """Whether ``thread`` still is as the host left it, as far as the change goes."""
        if self.kind == "delete":
            return not any(map(self._is_target, thread))
        said = "host" if self.kind == "add" else self._reworded
        return any(message.get("content") == said for message in thread)

    @property
    def _reworded(self) -> str:
        return f"{self.target} reworded"

    def _is_target(self, message: dict[str, Any]) -> bool:
        name = (message.get("metadata") or {}).get("m")
        return self.target in (name, message.get("content"))


__all__ = ["HostChange"]
