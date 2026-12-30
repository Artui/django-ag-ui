from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _asked,
    _copying,
    _sliding,
    _summarizing,
    _thread,
    _user,
)
from tests.agent.without_thread_copies import LOGS, without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)

_STRATEGIES = [_sliding, _summarizing, _copying]


@LOGS
@pytest.mark.parametrize("note", ["a note", "m1", "m2"])
async def test_a_run_that_resumed_nothing_and_was_sent_only_an_edit_begins_the_thread_anew(
    note: str, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _thread("nothing-resumed", _summarizing())
    await thread.turn("m0", notes=[])
    pair = [_user("m1", "m1"), _user("m2", "m2")]
    await thread.turn("pair", source="m0", posted=pair, notes=[])
    edited = [_user("m2", "m2 edited")]
    await thread.turn("again", posted=edited, notes=[[note]], killed=True)

    await thread.turn("m3", source="again", notes=[])

    asked = [prompt for prompt in _asked(thread) if prompt[0].startswith("m")]
    # The older log does not say that the client posted none of the turns ahead of the edit.
    ahead = [] if copied else [("m0", "m0"), ("m1", "m1")]
    assert asked == [*ahead, ("m2", "m2 edited"), ("m3", "m3")]


@pytest.mark.parametrize("strategy", _STRATEGIES)
async def test_what_another_branch_sent_with_its_first_prompt_goes(strategy: Any) -> None:
    thread = await _thread("another-first", strategy())
    await thread.turn("m0", notes=[])
    await thread.turn("m1", source="m0", notes=["a note"], killed=True)
    branch = [_user("m2", "m2"), _user("m0", "m0 edited")]
    await thread.turn("branch", source="m1", posted=branch, notes=[])

    await thread.turn("m3", source="m1", notes=[])

    asked = [prompt for prompt in _asked(thread) if prompt[0].startswith("m")]
    assert asked == [("m0", "m0"), ("m1", "m1"), ("m3", "m3")]
