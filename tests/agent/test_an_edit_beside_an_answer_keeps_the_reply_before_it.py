from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_prompts_posted_together_to_a_killed_run import (
    _FIRST_EDIT,
    _NEW,
    _RESULT,
    _Asker,
)
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("posted", [[_FIRST_EDIT, _RESULT], [_FIRST_EDIT, _RESULT, _NEW]])
async def test_a_reply_stays_where_its_prompt_was_edited_beside_an_answer_to_a_later_call(
    posted: Any,
) -> None:
    asker = _Asker(await _user_named("asker"), None)
    await asker.answered(posted, notes=[])
    before = asker.row[:-2]
    assert _said(before)[:3] == ["m1 edited", "Answer 1.", "m2"]

    await asker.turn("m5", source="m3", posted=[_user("m4", "m4 edited")], notes=[])

    assert asker.row[: len(before)] == before
    assert _said(asker.row[len(before) :]) == ["m4 edited", "Answer 5."]
