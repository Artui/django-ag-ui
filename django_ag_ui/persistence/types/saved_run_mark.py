from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from django_ag_ui.persistence.types.host_change import HostChange
from django_ag_ui.persistence.types.run_stop import RunStop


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
    said: tuple[tuple[str, str], ...] = ()
    """The id and the digest of each prompt and answer the run stored, in order."""
    changed: tuple[HostChange, ...] = ()
    """What a host changed in the thread since a run stored it."""
    starts: tuple[str, ...] = ()
    """The first message of each post that was added to turns it did not show."""
    waits: tuple[str, ...] = ()
    """The calls the run ended on that a person has to answer."""
    stopped: RunStop | None = None
    """Why no run followed, where a page said so."""

    @classmethod
    def of(cls, content: Mapping[str, Any]) -> SavedRunMark | None:
        """The mark ``content`` holds, or ``None`` where it is not one a run writes."""
        run_id, last, asked = content.get("run"), content.get("last"), content.get("asked")
        if not isinstance(run_id, str) or not isinstance(last, str):
            return None
        named = asked if isinstance(asked, list) else []
        prompts = tuple(name for name in named if isinstance(name, str))
        begun = content.get("starts")
        starts = [one for one in begun if isinstance(one, str)] if isinstance(begun, list) else []
        held = content.get("waits")
        waits = [one for one in held if isinstance(one, str)] if isinstance(held, list) else []
        said, changed = content.get("said"), content.get("changed")
        pairs = [_pair(one) for one in said] if isinstance(said, list) else []
        found = [HostChange.of(one) for one in changed] if isinstance(changed, list) else []
        return cls(
            run_id,
            last,
            content.get("began") is True,
            prompts,
            said=tuple(pair for pair in pairs if pair is not None),
            changed=tuple(one for one in found if one is not None),
            starts=tuple(starts),
            waits=tuple(waits),
            stopped=RunStop.of(content.get("stopped")),
        )

    def on(self, last: str | None) -> SavedRunMark:
        return replace(self, is_last=self.began or last == self.last)

    def content(self) -> dict[str, Any]:
        whole: dict[str, Any] = {"run": self.run_id, "last": self.last}
        if self.said:
            whole["said"] = [[*pair] for pair in self.said]
        if self.changed:
            whole["changed"] = [change.content() for change in self.changed]
        if self.starts:
            whole["starts"] = [*self.starts]
        if self.waits:
            whole["waits"] = [*self.waits]
        if self.stopped is not None:
            whole["stopped"] = self.stopped.content()
        return {**whole, "began": True, "asked": [*self.asked]} if self.began else whole


def _pair(entry: Any) -> tuple[str, str] | None:
    whole = isinstance(entry, list) and [type(one) for one in entry] == [str, str]
    return (entry[0], entry[1]) if whole else None


__all__ = ["SavedRunMark"]
