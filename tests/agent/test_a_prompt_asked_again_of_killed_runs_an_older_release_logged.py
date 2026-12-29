from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_prompt_edited_in_a_run_killed_before_its_save import _two_turns
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _asked,
    _sliding,
    _summarizing,
)
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_resumed_history_through_the_view import _user
from tests.agent.without_thread_copies import without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("strategy", [_sliding, _summarizing])
async def test_the_turn_after_a_prompt_the_compaction_lost_goes_when_it_is_asked_again(
    strategy: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    without_thread_copies(monkeypatch)
    thread = await _two_turns("forgetful", strategy, 5)
    await thread.turn("m3", source="m2", killed=True)
    await thread.turn("m4", source="m3", killed=True)

    await thread.turn("m5", source="m4", posted=[_user("m3", "m3")], killed=True)
    await thread.turn("m6", source="m5")

    assert [name for name, _ in _asked(thread)] == ["m1", "m2", "m3", "m6"]
    assert "Answer 6." not in _said(thread.row)
