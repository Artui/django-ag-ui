from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tests.agent.replay.stored_less import stored_less
from tests.agent.replay.verdict import Verdict, verdict

# Per sequence, the outcomes of its killed play and of its saved twin.
Plays = dict[str, dict[str, list[dict[str, Any]]]]

_FACTS = {
    "took": "taken differently",
    "passed": "resumed from another run",
    "thread": "stored differently",
    "strange": "ids the client knows",
    "read": "read by the model",
}


@dataclass
class Comparison:
    """Sets of sequence names. Never totals: a fix and a new fault would cancel out."""

    # What differs between the two versions, and what this one no longer stores.
    changed: dict[str, list[str]] = field(default_factory=dict)
    less: dict[str, list[str]] = field(default_factory=dict)
    # The names under each verdict, on the version compared with and on this one.
    before: dict[Verdict, set[str]] = field(default_factory=dict)
    now: dict[Verdict, set[str]] = field(default_factory=dict)

    @property
    def worse(self) -> set[str]:
        """Stored right before and wrong now."""
        return self.before[Verdict.RIGHT] & self.now[Verdict.WRONG]

    @property
    def fixed(self) -> set[str]:
        """Stored wrong before and right now."""
        return self.before[Verdict.WRONG] & self.now[Verdict.RIGHT]

    @property
    def lost(self) -> set[str]:
        """Compared before and not now, which is no fix."""
        return self.now[Verdict.APART] - self.before[Verdict.APART]


def _differences(before: dict[str, Any], now: dict[str, Any]) -> list[str]:
    found = []
    for play in ("killed", "saved"):
        for fact, said in _FACTS.items():
            pairs = zip(before[play], now[play], strict=False)
            runs = [one["run"] for one, other in pairs if one.get(fact) != other.get(fact)]
            if runs:
                found.append(f"{play}: {said} at {', '.join(runs)}")
        if len(before[play]) != len(now[play]):
            found.append(f"{play}: played to {before[play][-1]['run']}, now {now[play][-1]['run']}")
    return found


def compare(before: Plays, now: Plays) -> Comparison:
    """Compare two versions over the same sequences, by name."""
    if before.keys() != now.keys():
        raise ValueError(f"not the same sequences: {sorted(before.keys() ^ now.keys())}")
    result = Comparison()
    for name in before:
        found = _differences(before[name], now[name])
        if found:
            result.changed[name] = found
        gone = stored_less(before[name], now[name])
        if gone:
            result.less[name] = gone
    for said, plays in ((result.before, before), (result.now, now)):
        said.update({kind: set() for kind in Verdict})
        for name, pair in plays.items():
            said[verdict(pair["killed"], pair["saved"])].add(name)
    return result


__all__ = ["Comparison", "Plays", "compare"]
