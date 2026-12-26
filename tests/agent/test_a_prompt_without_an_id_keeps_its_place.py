from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.ui.ag_ui._utils import UPLOADED_FILE_ACTIVITY_TYPE

from tests.agent.test_agui_view import _ThreadStore
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import _prompt, _run, _users, _view
from tests.agent.test_resumed_history_through_the_view import _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_FILE = {"file_id": "f1", "provider_name": "openai"}


async def _thread(*posted: Any) -> tuple[Any, _ThreadStore]:
    store = _ThreadStore()
    view = _view(await _user_named("nameless"), store, "A1", "A2", "A3", "A4")
    await _run(view, "r0", *posted)
    return view, store


async def test_a_prompt_with_a_blank_id_is_stored_once_where_the_next_is_edited() -> None:
    blank, edit = _prompt("", "blank"), _prompt("p2", "two edited")
    view, store = await _thread(blank, _prompt("p2", "two"))

    await _run(view, "r1", edit, source="r0")
    await _run(view, "r2", _prompt("p3", "three"), source="r1")

    assert _users(store) == [blank, edit, _prompt("p3", "three")]


@pytest.mark.parametrize("earlier", [[], [_prompt("p0", "zero")]], ids=["first", "later"])
async def test_two_prompts_sent_under_one_id_both_come_back_after_a_branch(earlier: Any) -> None:
    view, store = await _thread(*earlier, _prompt("p", "one"), _prompt("p", "two"))
    await _run(view, "b", _prompt("q", "branch"))

    await _run(view, "r1", _prompt("p3", "three"), source="r0")

    told = [message["content"] for message in _users(store)]
    assert told == [*(one["content"] for one in earlier), "one", "two", "three"]


@pytest.mark.parametrize("branched", [False, True])
async def test_a_prompt_with_a_blank_id_keeps_its_metadata_in_a_later_run(branched: bool) -> None:
    view, store = await _thread(_prompt("p0", "zero"))
    await _run(view, "r1", _prompt("p1", "one"), _prompt("", "blank"), source="r0")
    if branched:
        await _run(view, "b", _prompt("q", "branch"))

    await _run(view, "r2", _prompt("p2", "two"), source="r1")

    sent = [("p0", "zero"), ("p1", "one"), ("", "blank"), ("p2", "two")]
    assert _users(store) == [_prompt(*one) for one in sent]


async def test_two_later_prompts_sent_under_one_id_both_stay() -> None:
    view, store = await _thread(_prompt("p0", "zero"))
    await _run(view, "r1", _prompt("p", "one"), _prompt("p", "two"), source="r0")

    await _run(view, "r2", _prompt("p3", "three"), source="r1")

    assert [message["content"] for message in _users(store)] == ["zero", "one", "two", "three"]


@pytest.mark.parametrize("again", [_prompt("p2", "two"), _prompt("p1", "edited")])
async def test_an_uploaded_file_is_not_stored_as_a_prompt_of_its_own(again: Any) -> None:
    kind = UPLOADED_FILE_ACTIVITY_TYPE
    file = {"id": "a1", "role": "activity", "activityType": kind, "content": _FILE}
    first = _prompt("p1", "read it")
    view, store = await _thread(file, first)

    await _run(view, "r1", again, source="r0")

    assert _users(store) == ([first, again] if again["id"] == "p2" else [again])
