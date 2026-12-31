from __future__ import annotations

from enum import StrEnum
from typing import Any


class Verdict(StrEnum):
    """How a killed sequence compares with its twin, the same runs all saved."""

    RIGHT = "right"
    WRONG = "wrong"
    # The server took a run in one and refused it in the other, or refused to go on from the run it
    # resumes, which had left steps: no longer the same sequence.
    APART = "apart"


def took(outcome: dict[str, Any]) -> str:
    """How the server took a run, with the runs it could not go on from though they left steps."""
    return " ".join([outcome["took"], *(f"past {run}" for run in outcome.get("refused", ()))])


def verdict(killed: list[dict[str, Any]], saved: list[dict[str, Any]]) -> Verdict:
    """Compare each thread both plays stored, up to the run where they part."""
    for one, other in zip(killed, saved, strict=False):
        if took(one) != took(other):
            return Verdict.APART
        if "thread" in one and one["thread"] != other["thread"]:
            return Verdict.WRONG
    return Verdict.RIGHT


__all__ = ["Verdict", "took", "verdict"]
