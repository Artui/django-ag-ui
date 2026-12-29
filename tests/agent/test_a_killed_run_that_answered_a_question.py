from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_note_of_a_run_killed_before_its_save import _shape
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_prompts_posted_together_to_a_killed_run import (
    _EDIT,
    _FIRST_EDIT,
    _NEW,
    _RESULT,
    _SAME,
    _Asker,
)
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _user_named,
)

pytestmark = pytest.mark.django_db(transaction=True)

_KEEPS = pytest.mark.parametrize("keep", [1, 3, None])
_STEPS = ["call", "result", "Answer 4.", "m4", "Answer 5."]
_ASKED = ["m2", "call", "result"]


async def _answered(
    posted: list[dict[str, Any]], keep: int | None, **script: Any
) -> tuple[_Asker, _Asker]:
    """Two threads whose third run answers the question, and was killed in the second of them."""
    saved, killed = [_Asker(await _user_named(f"asker-{at}"), keep) for at in range(2)]
    await saved.answered(posted, **script)
    await killed.answered(posted, killed=True, **script)
    _assert_no_id_twice(killed.row)
    return saved, killed


@_KEEPS
@pytest.mark.parametrize(
    ("posted", "said"),
    [
        ([_RESULT, _EDIT], ["m1", "Answer 1.", "m2 edited"]),
        ([_RESULT, _SAME], ["m1", "Answer 1.", "m2"]),
        ([_RESULT, _FIRST_EDIT], ["m1 edited"]),
        ([_RESULT], ["m1", "Answer 1.", *_ASKED]),
        ([_RESULT, _NEW], ["m1", "Answer 1.", *_ASKED, "new"]),
        ([_FIRST_EDIT, _RESULT], ["m1 edited", "Answer 1.", *_ASKED]),
    ],
    ids=["edited", "unedited", "an-earlier-one", "alone", "then-new", "after-an-edit"],
)
async def test_no_call_is_left_without_its_result_when_a_compaction_removed_it(
    posted: Any, said: list[str], keep: int | None
) -> None:
    saved, killed = await _answered(posted, keep, notes=[()])

    assert _said(killed.row) == [*said, *_STEPS]
    assert _shape(killed.row) == _shape(saved.row)
