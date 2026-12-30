from __future__ import annotations

from typing import Any

from tests.agent.replay.host_change import HostChange
from tests.agent.replay.step import Step

_FILE = {"type": "data", "value": "aGk=", "mimeType": "image/png"}


def _step(
    run: str, posted: list[dict[str, Any]], *script: str, killed: bool = False, whole: bool = False
) -> Step:
    """``run`` is ``r1 r0``: a run and the one it resumes, or posts the thread of if ``whole``."""
    run_id, _, source = run.partition(" ")
    return Step(run_id, source or None, "decided", posted, whole, [*script], killed)


def _prompt(name: str, content: Any = None) -> list[dict[str, Any]]:
    message = {"id": name, "role": "user", "content": content or name, "metadata": {"m": name}}
    return [message]


def _result(call: str) -> list[dict[str, Any]]:
    return [{"id": f"of-{call}", "role": "tool", "toolCallId": call, "content": "blue"}]


def _host(change: HostChange, *, killed_first: bool) -> list[Step | HostChange]:
    second = _step("r1 r0", _prompt("u2"), "A1", killed=killed_first)
    third = _step("r2 r1", _prompt("u3"), "A2", killed=not killed_first)
    fourth = _step("r3 r2", _prompt("u4"), "A3")
    return [_FIRST, second, change, third, fourth]


_FIRST = _step("r0", _prompt("u1"), "A0")
_SECOND = _step("r1 r0", _prompt("u2"), "A1")


def _branched(*, killed: bool) -> list[Step | HostChange]:
    """Two branches that go on from the second run, then the first of them again."""
    third = _step("r2 r1", _prompt("u3"), "A2", killed=killed)
    fourth, fifth = _step("r3 r1", _prompt("u4"), "A3"), _step("r4 r2", _prompt("u5"), "A4")
    return [_FIRST, _SECOND, third, fourth, fifth]


def _killed_twice(run: str, posted: list[dict[str, Any]]) -> list[Step | HostChange]:
    """A killed run that is posted ``posted``, then a killed one and one that is saved."""
    third, fourth = (
        _step(run, posted, "A2", killed=True),
        _step("r3 r2", _prompt("u3"), "A3", killed=True),
    )
    return [_FIRST, _SECOND, third, fourth, _step("r4 r3", _prompt("u4"), "A4")]


# What the owner decided a resume stores: the runs, then the thread the last one leaves.
DECIDED: dict[str, tuple[int | None, list[Step | HostChange], list[str]]] = {
    "another_branch_goes_after_a_compaction": (
        1,
        _branched(killed=False),
        ["u1", "A0", "u2", "A1", "u3", "A2", "u5", "A4"],
    ),
    "another_branch_goes_when_a_killed_run_is_resumed": (
        1,
        _branched(killed=True),
        ["u1", "A0", "u2", "A1", "u3", "A2", "u5", "A4"],
    ),
    "an_edited_prompt_loses_its_old_answer": (
        2,
        _killed_twice("r2 r1", _prompt("u2", "u2 edited")),
        ["u1", "A0", "u2 edited", "A2", "u3", "A3", "u4", "A4"],
    ),
    "a_prompt_posted_alone_is_added_to_the_thread": (
        1,
        _killed_twice("r2", _prompt("alone")),
        ["u1", "A0", "u2", "A1", "alone", "A2", "u3", "A3", "u4", "A4"],
    ),
    "the_turns_posted_since_a_prompt_alone_leave_the_ones_before": (
        None,
        [
            _FIRST,
            _SECOND,
            _step("r2", _prompt("alone"), "note", "A2", killed=True),
            _step("r3 r2", _prompt("u3"), "A3", killed=True, whole=True),
            _step("r4 r3", _prompt("u4"), "A4", whole=True),
        ],
        ["u1", "A0", "u2", "A1", "alone", "call", "result", "A2", "u3", "A3", "u4", "A4"],
    ),
    "a_picture_in_place_of_a_prompt_drops_its_old_text": (
        2,
        _killed_twice("r2 r1", _prompt("u2", [{"type": "image", "source": _FILE}])),
        ["u1", "A0", "u2 [image]", "A2", "u3", "A3", "u4", "A4"],
    ),
    "a_killed_run_that_answered_a_question_keeps_both": (
        None,
        [
            _step("r0", _prompt("u1"), "ask"),
            _step("r1 r0", _result("r0-c1"), "note", "A1", killed=True),
            _step("r2 r1", _prompt("u2"), "A2"),
        ],
        ["u1", "call", "result", "call", "result", "A1", "u2", "A2"],
    ),
    "a_half_answer_of_a_killed_run_stays": (
        None,
        [
            _FIRST,
            _step("r1 r0", _prompt("u2"), "note", "BREAK", killed=True),
            _step("r2 r1", _prompt("u3"), "A2"),
        ],
        ["u1", "A0", "u2", "call", "result", "half r1", "u3", "A2"],
    ),
    "a_prompt_the_host_added_before_a_killed_run_stays": (
        None,
        _host(HostChange("add", "u2"), killed_first=False),
        ["u1", "A0", "host", "u2", "A1", "u3", "A2", "u4", "A3"],
    ),
    "a_prompt_the_host_added_after_a_killed_run_stays": (
        None,
        _host(HostChange("add", "u2"), killed_first=True),
        ["u1", "A0", "host", "u2", "A1", "u3", "A2", "u4", "A3"],
    ),
    "a_prompt_the_host_reworded_keeps_its_wording": (
        None,
        _host(HostChange("reword", "u2"), killed_first=True),
        ["u1", "A0", "u2 reworded", "A1", "u3", "A2", "u4", "A3"],
    ),
    "a_prompt_the_host_deleted_before_a_killed_run_stays_deleted": (
        None,
        _host(HostChange("delete", "u1"), killed_first=False),
        ["A0", "u2", "A1", "u3", "A2", "u4", "A3"],
    ),
    "an_answer_the_host_reworded_keeps_its_wording": (
        None,
        _host(HostChange("reword", "A0"), killed_first=False),
        ["u1", "A0 reworded", "u2", "A1", "u3", "A2", "u4", "A3"],
    ),
    "an_answer_the_host_deleted_stays_deleted": (
        None,
        _host(HostChange("delete", "A0"), killed_first=False),
        ["u1", "u2", "A1", "u3", "A2", "u4", "A3"],
    ),
    "the_turns_after_a_first_prompt_the_host_deleted_stay_after_a_compaction": (
        1,
        [
            _step("r0", _prompt("u1"), "ask"),
            HostChange("delete", "u1"),
            _step("r1 r0", [*_result("r0-c1"), *_prompt("u2")], "note", "FAIL"),
            _step("r2 r1", _prompt("u3"), "note", "FAIL", killed=True),
            _step("r3 r2", _prompt("u4"), "A3"),
        ],
        ["call", "result", "u2", "call", "result", "u3", "call", "result", "u4", "A3"],
    ),
}


__all__ = ["DECIDED"]
