from __future__ import annotations

from collections.abc import Sequence

import pytest
from ag_ui.core import UserMessage

from django_ag_ui.agent.changes_since import changes_since
from django_ag_ui.persistence.types.host_change import HostChange


def _gone(name: str, after: str | None) -> HostChange:
    return HostChange(name, ("p1",), None, after)


_THREAD = [UserMessage(id=name, content=name) for name in ("u1", "u2", "u3", "u4")]


@pytest.mark.parametrize(
    ("changes", "first", "left"),
    [
        ([_gone("x", None)], 0, ["x"]),
        ([_gone("x", None)], 2, []),
        ([_gone("x", "u1")], 2, []),
        ([_gone("x", "u2")], 2, []),
        ([_gone("x", "u3")], 2, ["x"]),
        ([_gone("x", "y"), _gone("y", "u1")], 2, []),
        ([_gone("x", "y"), _gone("y", "u4")], 2, ["x", "y"]),
        ([_gone("x", "y"), _gone("y", "x")], 2, []),
        ([_gone("x", "start"), _gone("start", "u2")], 2, ["x", "start"]),
        ([HostChange("u2", ("p1",), "p2", "u1"), HostChange("u3", ("p1",), "p2", "u2")], 2, ["u3"]),
    ],
    ids=[
        "the-whole-thread-is-read",
        "ahead-of-every-prompt",
        "in-a-turn-ahead",
        "in-the-last-turn-ahead",
        "in-a-turn-read",
        "in-a-turn-ahead-whose-prompt-went-too",
        "in-a-turn-read-whose-prompt-went-too",
        "in-a-record-that-names-a-circle",
        "at-the-start-itself",
        "reworded",
    ],
)
def test_only_a_change_in_what_the_model_reads_is_left(
    changes: Sequence[HostChange], first: int, left: list[str]
) -> None:
    kept = changes_since(changes, _THREAD, first, ("start", "u3"))

    assert [change.id for change in kept] == left
