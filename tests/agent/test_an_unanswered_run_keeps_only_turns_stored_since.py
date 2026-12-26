from __future__ import annotations

import pytest

from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _sliding, _thread
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import _AddsAPromptEarly, _image
from tests.agent.test_resumed_history_through_the_view import _user

pytestmark = pytest.mark.django_db(transaction=True)


async def test_a_run_that_failed_and_was_saved_drops_the_turns_stored_since() -> None:
    thread = await _thread("saver", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("failed", source="m1", notes=[], fails=True)
    await thread.turn("m2", source="failed", notes=[])

    await thread.turn("last", source="failed", notes=[])

    assert _said(thread.row) == ["m1", "Answer 1.", "failed", "last", "Answer 4."]


async def test_an_edit_of_the_unanswered_prompt_keeps_the_turns_stored_since() -> None:
    thread = await _thread("editor", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("failed", source="m1", notes=[], fails=True, killed=True)

    edit = [_user("failed", "failed edited")]
    await thread.turn("last", source="failed", posted=edit, notes=[])

    assert _said(thread.row) == ["m1", "Answer 1.", "m2", "Answer 2.", "failed edited", "Answer 4."]


async def test_an_unanswered_run_after_a_killed_answer_keeps_the_turns_stored_since() -> None:
    thread = await _thread("chained", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("answered", source="m1", notes=[], killed=True)
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("failed", source="answered", notes=[], fails=True, killed=True)

    await thread.turn("last", source="failed", notes=[])

    kept = ["m1", "Answer 1.", "m2", "Answer 3.", "answered", "Answer 2.", "failed"]
    assert _said(thread.row) == [*kept, "last", "Answer 5."]


async def test_a_thread_that_a_failed_edit_cut_is_brought_back_whole() -> None:
    thread = await _thread("cutter", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    edit = [_user("new", "new"), _user("m1", "m1 edited")]
    await thread.turn("edit", source="m2", posted=edit, notes=[], fails=True)

    await thread.turn("last", source="m2", notes=[])

    kept = ["m1", "Answer 1.", "m2", "Answer 2."]
    assert _said(thread.row) == [*kept, "last", "Answer 4."]


async def test_a_prompt_sent_again_beside_one_that_is_sent_again_keeps_its_answer() -> None:
    thread = await _thread("repeater", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    both = [_user("m2", "m2"), _user("m3", "m3")]
    await thread.turn("both", source="m2", posted=both, notes=[])

    await thread.turn("last", source="both", posted=[_user("m3", "m3")], notes=[])

    assert _said(thread.row) == ["m1", "Answer 1.", "m2", "Answer 2.", "m3", "Answer 4."]


async def test_an_edit_of_a_stored_prompt_drops_the_turns_stored_since() -> None:
    thread = await _thread("rewriter", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("failed", source="m1", notes=[], fails=True, killed=True)

    edit = [_user("m1", "m1 edited")]
    await thread.turn("last", source="failed", posted=edit, notes=[])

    assert _said(thread.row) == ["m1 edited", "Answer 4."]


async def test_a_thread_whose_first_prompt_was_edited_since_is_brought_back_whole() -> None:
    thread = await _thread("rewound", _sliding(), capabilities=[])
    both = [_user("m1", "m1"), _user("m2", "m2")]
    await thread.turn("start", posted=both, notes=[])
    await thread.turn("failed", source="start", notes=[], fails=True, killed=True)
    edit = [_user("new", "new"), _user("m1", "m1")]
    await thread.turn("edit", source="start", posted=edit, notes=[])

    await thread.turn("last", source="failed", notes=[])

    assert _said(thread.row) == ["m1", "m2", "Answer 1.", "failed", "last", "Answer 4."]


async def test_an_edit_keeps_the_tool_result_before_it_after_the_thread_was_cut_again() -> None:
    thread = await _thread("looker", _sliding(), capabilities=[])
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", fails=True, killed=True)
    both = [_user("m3", "m3"), _user("m4", "m4")]
    await thread.turn("m4", source="m2", posted=both, notes=[], killed=True)
    edit = [_user("m3", "m3 edited")]
    await thread.turn("edit", source="m4", posted=edit, notes=[])
    whole = [message["role"] for message in thread.row]
    again = [_user("m2", "m2")]
    await thread.turn("again", source="edit", posted=again, notes=[], fails=True)

    await thread.turn("last", source="edit", notes=[])

    assert whole == ["user", "assistant", "user", "assistant", "tool", "user", "assistant"]
    assert [message["role"] for message in thread.row] == [*whole, "user", "assistant"]


async def test_an_answer_is_stored_once_where_a_host_adds_a_prompt_to_an_unanswered_run() -> None:
    thread = await _thread("host", _sliding(), capabilities=[_AddsAPromptEarly()])
    await thread.turn("m1", [_image()], notes=[])
    await thread.turn("failed", source="m1", notes=[], fails=True, killed=True)

    await thread.turn("last", source="failed", notes=[])

    roles = ["user", "assistant", "user", "user", "assistant"]
    assert [message["role"] for message in thread.row] == roles
