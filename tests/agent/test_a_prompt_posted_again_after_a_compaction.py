from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _STRATEGIES, _asked, _thread
from tests.agent.test_prompts_posted_together_to_a_killed_run import _posted_together
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)


@_STRATEGIES
@pytest.mark.parametrize("keep", [1, 3, 5])
@pytest.mark.parametrize("again", ["m1", "m2"])
@pytest.mark.parametrize("first", [[], [()]], ids=["compacts-later", "compacted-before"])
async def test_a_prompt_posted_again_after_a_compaction_is_stored_once_in_its_place(
    strategy: Any, keep: int, again: str, first: Any
) -> None:
    thread = await _thread("repeater", strategy(keep))
    await thread.turn("m1", notes=first)
    await thread.turn("m2", source="m1", notes=[])
    before = thread.row
    posted = [_user(again, again), _user("m3", "m3")]
    await thread.turn("m3", source="m2", posted=posted, notes=[(), ()], killed=True)

    await thread.turn("m4", source="m3", notes=[])

    assert _asked(thread) == [(name, name) for name in ("m1", "m2", "m3", "m4")]
    assert thread.row[: len(before)] == before


@_STRATEGIES
@pytest.mark.parametrize("keep", [1, 3, 5])
@pytest.mark.parametrize(
    "posted",
    [
        [_user("m2", "m2"), _user("twin", "m2")],
        [_user("twin", "m2"), _user("m2", "m2")],
        [_user("m1", "m1"), _user("twin", "m1"), _user("m3", "m3")],
        [_user("twin", "same"), _user("twin-2", "same"), _user("m3", "m3")],
    ],
    ids=["after", "before", "of-an-older-one", "both-new"],
)
async def test_two_prompts_with_one_text_are_both_stored(
    posted: Any, strategy: Any, keep: int
) -> None:
    saved, killed = await _posted_together([posted], strategy, keep)

    assert _asked(killed) == _asked(saved)
    assert {message["id"] for message in posted} <= {name for name, _ in _asked(killed)}
