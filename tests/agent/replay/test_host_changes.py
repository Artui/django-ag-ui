from __future__ import annotations

from typing import Any

import pytest

from tests.agent.replay.host_change import HostChange
from tests.agent.replay.lost_host_change import lost_host_change
from tests.agent.replay.make_sequence import make_sequence
from tests.agent.replay.play_pair import play_pair

pytestmark = pytest.mark.django_db(transaction=True)


# Six of these lost the change when a run was stored from its own history.
@pytest.mark.parametrize("seed", range(20, 40))
async def test_what_a_host_changed_between_two_runs_stays_changed(seed: int) -> None:
    sequence, pair = make_sequence("hosts", seed), await play_pair("hosts", seed)

    assert any(isinstance(step, HostChange) for step in sequence.steps)
    assert {name: lost_host_change(sequence, play) for name, play in pair.items()} == {
        "killed": None,
        "saved": None,
    }


@pytest.mark.parametrize(
    ("change", "left"),
    [
        (HostChange("add", "u1"), ["host", "u1", "A-r0"]),
        (HostChange("add", "A-r0", after=True), ["u1", "A-r0", "host"]),
        (HostChange("reword", "u1"), ["u1 reworded", "A-r0"]),
        (HostChange("delete", "A-r0"), ["u1"]),
        (HostChange("delete", "gone"), None),
    ],
)
def test_a_change_is_held_only_by_a_thread_it_was_made_in(change: Any, left: Any) -> None:
    thread = [
        {"id": "u1", "role": "user", "content": "u1", "metadata": {"m": "u1"}},
        {"id": "a", "role": "assistant", "content": "A-r0"},
    ]
    changed = change.apply([*thread])

    assert (changed and [message["content"] for message in changed]) == left
    assert changed is None or (change.holds(changed) and not change.holds(thread))
