from __future__ import annotations

from typing import Any

from tests.agent.replay.host_change import HostChange
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step


def lost_host_change(sequence: Sequence, play: list[dict[str, Any]]) -> str | None:
    """The change a host made that the last thread of ``play`` lacks though no post replaced it."""
    at = next((n for n, step in enumerate(sequence.steps) if isinstance(step, HostChange)), None)
    if at is None or len(play) <= at or "left" not in play[at]:
        return None
    change, last = sequence.steps[at], next((one for one in play[::-1] if "thread" in one), None)
    assert isinstance(change, HostChange)
    if last is None or play.index(last) < at or _is_replaced(sequence, at):
        return None
    return None if change.holds(last["thread"]) else f"{change}, at {last['run']}"


def _is_replaced(sequence: Sequence, at: int) -> bool:
    """Whether a later run went on from an older one, or was sent something said before."""
    before = [step for step in sequence.steps[:at] if isinstance(step, Step)]
    names = {message["id"] for step in before for message in step.posted}
    last = before[-1].run_id if before else None
    for step in sequence.steps[at + 1 :]:
        assert isinstance(step, Step)
        again = any(message["id"] in names for message in step.posted)
        if again or step.whole or step.source != last:
            return True
        last = step.run_id
    return False


__all__ = ["lost_host_change"]
