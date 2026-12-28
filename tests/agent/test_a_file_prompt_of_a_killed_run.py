from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from ag_ui.core import UserMessage
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredSnapshot
from pydantic_ai.capabilities import CompactionThreshold

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.agent.with_file_prompts import with_file_prompts
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _sliding,
    _summarizing,
)
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _thread as _looking
from tests.agent.test_a_resume_after_a_branch_keeps_no_result_without_its_call import (
    _answer,
    _approval,
    _AskingThread,
    _options,
    _question,
    _shape,
)
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import (
    _DOWN,
    _OTHER_PNG,
    _AddsAPromptEarly,
    _captioned,
    _image,
    _prompt,
    _run,
    _view,
)
from tests.agent.test_resumed_history_through_the_view import _row, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_THIRD_PNG = "dGhpcmQ="
_ONE, _TWO, _LAST = _prompt("u1", "one"), _prompt("u3", "two"), _prompt("u9", "last")
_PICTURE = _prompt("u2", [_image()])
_OTHER_PICTURE = _prompt("u2", [_image(_OTHER_PNG)])
_CAPTIONED = _prompt("u2", _captioned("look"))
_OTHER_CAPTIONED = _prompt("u2", _captioned("look", _OTHER_PNG))
_NEW = _prompt("u4", "new")

_KEEPS = pytest.mark.parametrize(
    "strategy",
    [None, _sliding(1), _sliding(3), _copying(1)],
    ids=["whole", "sliding-1", "sliding-3", "copying-1"],
)


async def _thread(
    strategy: Any, *runs: Sequence[dict[str, Any]], killed: Sequence[int] = ()
) -> _KilledStore:
    """The store after ``runs`` that each resume the one before, those ``killed`` never saved."""
    store = _KilledStore()
    small = [] if strategy is None else [strategy, CompactionThreshold(tokens=15)]
    answers = [f"answer {at}" for at in range(len(runs))]
    user = await _user_named(f"sender-{len(killed)}")
    view = _view(user, store, *answers, capabilities=small, run_store=DefaultRunStore())
    for at, posted in enumerate(runs):
        store.killed = at in killed
        await _run(view, f"r{at}", *posted, source=f"r{at - 1}" if at else None)
    return store


def _said(store: _KilledStore) -> list[tuple[str, Any]]:
    """Each prompt of the thread by its id, and each answer."""
    return [
        (message["id"] if message["role"] == "user" else "", message["content"])
        for message in _row(store)
    ]


def _told(*prompts: dict[str, Any]) -> list[tuple[str, Any]]:
    return [(prompt["id"], prompt["content"]) for prompt in prompts]


@_KEEPS
@pytest.mark.parametrize("stored", [_PICTURE, _prompt("u2", "look")], ids=["picture", "text"])
async def test_a_stored_prompt_sent_again_as_another_file_replaces_what_followed_it(
    strategy: Any, stored: Any
) -> None:
    runs = [_ONE], [stored], [_TWO], [_OTHER_PICTURE], [_LAST]
    saved, killed = [await _thread(strategy, *runs, killed=which) for which in ((), (3,))]

    assert _said(killed) == _said(saved)
    assert _said(killed) == [
        *_told(_ONE),
        ("", "answer 0"),
        *_told(_OTHER_PICTURE),
        ("", "answer 3"),
        *_told(_LAST),
        ("", "answer 4"),
    ]


@_KEEPS
@pytest.mark.parametrize(
    ("stored", "again"),
    [(_PICTURE, _OTHER_PICTURE), (_CAPTIONED, _OTHER_CAPTIONED)],
    ids=["picture", "captioned"],
)
async def test_a_prompt_with_another_file_ahead_of_a_new_one_replaces_what_followed_it(
    strategy: Any, stored: Any, again: Any
) -> None:
    runs = [_ONE], [stored], [_TWO], [again, _NEW], [_LAST]
    saved, killed = [await _thread(strategy, *runs, killed=which) for which in ((), (3,))]

    assert _said(killed) == _said(saved)
    assert _said(killed) == [
        *_told(_ONE),
        ("", "answer 0"),
        *_told(again, _NEW),
        ("", "answer 3"),
        *_told(_LAST),
        ("", "answer 4"),
    ]


@_KEEPS
@pytest.mark.parametrize(
    ("first", "again"),
    [(_OTHER_PICTURE, _PICTURE), (_OTHER_CAPTIONED, _CAPTIONED)],
    ids=["picture", "captioned"],
)
async def test_a_file_changed_between_two_killed_runs_replaces_what_followed_it(
    strategy: Any, first: Any, again: Any
) -> None:
    runs = [_ONE], [first], [_TWO], [again, _NEW], [_LAST]
    saved, killed = [await _thread(strategy, *runs, killed=which) for which in ((), (1, 2, 3))]

    assert _said(killed) == _said(saved)
    assert [one for one in _said(killed) if one[0]] == _told(_ONE, again, _NEW, _LAST)


@_KEEPS
async def test_an_unchanged_picture_ahead_of_a_new_prompt_keeps_its_answer(strategy: Any) -> None:
    runs = [_ONE], [_PICTURE], [_PICTURE, _NEW], [_LAST]
    saved, killed = [await _thread(strategy, *runs, killed=which) for which in ((), (2,))]

    assert _said(killed) == _said(saved)
    assert _said(killed)[2:5] == [*_told(_PICTURE), ("", "answer 1"), *_told(_NEW)]


@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize("make", [_sliding, _copying, _summarizing])
@pytest.mark.parametrize(
    ("stored", "again"),
    [(_PICTURE, _OTHER_PICTURE), (_CAPTIONED, _OTHER_CAPTIONED)],
    ids=["picture", "captioned"],
)
async def test_the_new_file_outlives_a_second_killed_run_whose_compaction_removed_it(
    stored: Any, again: Any, make: Any, keep: int
) -> None:
    runs = [_ONE], [stored], [again], [_TWO], [_LAST]
    said = _said(await _thread(make(keep), *runs, killed=(2, 3)))

    assert ("", "answer 1") not in said
    assert [one for one in said if one[0]] == _told(_ONE, again, _TWO, _LAST)


@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("make", [_sliding, _copying, _summarizing])
@pytest.mark.parametrize("old", [[_image()], "look"], ids=["picture", "text"])
async def test_a_prompt_whose_new_picture_is_gone_stays_as_it_was_without_its_old_answer(
    old: Any, make: Any, killed: bool
) -> None:
    thread = await _looking("looker", make())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", old, source="m1", killed=killed, notes=[])
    again = [_prompt("m2", [_image(_OTHER_PNG)])]
    await thread.turn("m2b", posted=again, source="m2", killed=True)
    await thread.turn("m3", source="m2b", notes=[])

    # Only the copying strategy kept the new picture.
    shown = again[0]["content"] if make is _copying else old
    assert _shape(thread.row) == [
        "m1:m1",
        "assistant",
        f"m2:{shown}",
        "call:c1",
        "result:c1",
        "assistant",
        "m3:m3",
        "assistant",
    ]


@pytest.mark.parametrize("make", [_sliding, _summarizing])
async def test_a_new_picture_that_is_gone_leaves_no_empty_prompt(make: Any) -> None:
    thread = await _looking("sender", make())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", [_image()], source="m1", killed=True)
    await thread.turn("m3", source="m2", notes=[])

    assert _shape(thread.row) == [
        "m1:m1",
        "assistant",
        "call:c1",
        "result:c1",
        "assistant",
        "m3:m3",
        "assistant",
    ]


async def test_a_picture_sent_to_a_run_from_before_a_branch_leaves_the_other_answers() -> None:
    thread = await _looking("brancher", _copying(3))
    await thread.turn("m1", notes=[])
    await thread.turn("m2", [_image()], source="m1", notes=[])
    await thread.turn("m3", source="m2", notes=[])
    branch = [_prompt("m2", [_image(_OTHER_PNG)])]
    await thread.turn("m2b", posted=branch, source="m1", notes=[])
    await thread.turn("m3b", posted=[_user("m3", "m3")], source="m2b", notes=[])
    answer = thread.row[-1]["content"]
    await thread.turn("m4", [_image(_THIRD_PNG)], source="m3", killed=True)
    await thread.turn("m5", source="m4", notes=[])

    at = [message["id"] for message in thread.row].index("m3")
    assert thread.row[at + 1]["content"] == answer


@pytest.mark.parametrize("make", [_sliding, _summarizing])
async def test_a_prompt_stored_without_its_picture_keeps_what_followed_it(make: Any) -> None:
    thread = await _looking("returner", make())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", _captioned("look"), source="m1", killed=True)
    await thread.turn("m3", source="m2", notes=[])
    stored = _shape(thread.row)
    assert stored[2] == f"m2:{_captioned('look')[:1]}"
    await thread.turn("m4", source="m2", killed=True)
    await thread.turn("m5", source="m4", notes=[])

    second = ["m4:m4", "call:c2", "result:c2", "assistant", "m5:m5", "assistant"]
    assert _shape(thread.row) == [*stored, *second]


@pytest.mark.parametrize("old", [None, "look"], ids=["new", "edited"])
@pytest.mark.parametrize("make", [_sliding, _copying, _summarizing])
async def test_a_blank_prompt_is_no_picture_that_is_gone(make: Any, old: str | None) -> None:
    thread = await _looking("blank", make())
    await thread.turn("m1", notes=[])
    if old is not None:
        await thread.turn("m2", old, source="m1", notes=[])
    source = "m1" if old is None else "m2"
    await thread.turn("m2b", posted=[_prompt("m2", "")], source=source, killed=True)
    await thread.turn("m3", source="m2b", notes=[])

    called = ["call:c1", "result:c1", "assistant"]
    assert _shape(thread.row) == ["m1:m1", "assistant", "m2:", *called, "m3:m3", "assistant"]


@pytest.mark.parametrize("make", [_sliding, _copying, _summarizing])
@pytest.mark.parametrize("keep", [1, 3])
async def test_an_edit_with_a_picture_does_not_get_the_text_it_replaced_back(
    keep: int, make: Any
) -> None:
    thread = await _looking("editor", make(keep))
    await thread.turn("m1", notes=[])
    await thread.turn("m1b", posted=[_prompt("m1", "older")], source="m1", notes=[])
    again = [_prompt("m1", _captioned("newer")), _prompt("m2", "two")]
    await thread.turn("m1c", posted=again, source="m1b", killed=True)
    await thread.turn("m2b", posted=[_prompt("m2", "two again")], source="m1c", notes=[])

    said = [message["content"] for message in thread.row if message["id"] == "m1"]
    assert [content[0] for content in said] == [_captioned("newer")[0]]


@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("make", [_sliding, _summarizing])
async def test_a_caption_whose_new_picture_is_gone_does_not_get_the_old_one_back(
    make: Any, killed: bool
) -> None:
    thread = await _looking("captioner", make())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", _captioned("look"), source="m1", killed=killed, notes=[])
    again = [_prompt("m2", _captioned("look", _OTHER_PNG))]
    await thread.turn("m2b", posted=again, source="m2", killed=True)
    await thread.turn("m3", source="m2b", notes=[])

    asked = [message["content"] for message in thread.row if message["id"] == "m2"]
    assert asked == [[_captioned("look")[0]]]


@_KEEPS
async def test_a_picture_among_several_prompts_is_kept_where_no_run_was_killed(
    strategy: Any,
) -> None:
    store = _KilledStore()
    small = [] if strategy is None else [strategy, CompactionThreshold(tokens=15)]
    user = await _user_named("batcher")
    view = _view(user, store, *"abc", capabilities=small, run_store=DefaultRunStore())
    sent = [
        _prompt("u1", _captioned("one")),
        _prompt("u2", [_image(_OTHER_PNG)]),
        _prompt("u3", [_image(_THIRD_PNG)]),
    ]
    await _run(view, "r0", *sent)
    await _run(view, "r1", again := _prompt("u3", [_image()]), source="r0")
    assert _said(store)[:3] == _told(*sent[:2], again)
    await _run(view, "r2", _NEW, source="r0")

    assert _said(store) == [*_told(*sent), ("", "a"), *_told(_NEW), ("", "c")]


@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("ask", [_question, _approval], ids=["question", "approval"])
async def test_a_picture_sent_with_the_answer_to_a_call_stands_ahead_of_its_reply(
    ask: Any, killed: bool
) -> None:
    thread = _AskingThread(await _user_named("asker"), ask=ask, **_options("sliding-3", True))
    result, resume = _answer(ask)
    await thread.send("m1", [_user("m1", "m1")])
    thread.asks = True
    await thread.send("m2", [_user("m2", "m2")], "m1")
    posted = [picture := _prompt("m3", [_image()]), *result]
    await thread.send("m3", posted, "m2", resume=resume, killed=killed, looks=True)
    await thread.send("m4", [_user("m4", "m4")], "m3")

    assert _shape(thread.row) == [
        "m1:m1",
        "assistant",
        "m2:m2",
        "call:ask-1",
        f"m3:{picture['content']}",
        "result:ask-1",
        "call:c1",
        "result:c1",
        "assistant",
        "m4:m4",
        "assistant",
    ]


async def test_a_killed_run_whose_snapshot_is_gone_keeps_its_prompt() -> None:
    store = _KilledStore()
    small = [_sliding(1), CompactionThreshold(tokens=15)]
    user = await _user_named("pruner")
    view = _view(user, store, *"abcd", capabilities=small, run_store=DefaultRunStore())
    await _run(view, "r0", _ONE)
    store.killed = True
    await _run(view, "r1", _CAPTIONED, source="r0")
    await _run(view, "r2", _TWO, source="r1")
    store.killed = False
    assert (await StoredSnapshot.objects.filter(run_id="r1").adelete())[0]
    await _run(view, "r3", _LAST, source="r2")

    # The copy that the next run's history still held.
    assert [one for one in _said(store) if one[0]] == _told(_ONE, _CAPTIONED, _TWO, _LAST)


@pytest.mark.parametrize("content", [[_image()], _captioned("look")], ids=["picture", "captioned"])
async def test_an_unanswered_file_posted_again_with_the_whole_thread_stays(content: Any) -> None:
    store = _KilledStore()
    small = [_sliding(1), CompactionThreshold(tokens=15)]
    user = await _user_named("poster")
    steps = ["a", _DOWN, *"bcd"]
    view = _view(user, store, *steps, capabilities=small, run_store=DefaultRunStore())
    await _run(view, "r0", _ONE)
    await _run(view, "r1", failed := _prompt("u2", content), source="r0")
    store.killed = True
    await _run(view, "r2", *_row(store), _TWO)
    await _run(view, "r3", _NEW, source="r2")
    store.killed = False
    await _run(view, "r4", _LAST, source="r3")

    assert [one for one in _said(store) if one[0]] == _told(_ONE, failed, _TWO, _NEW, _LAST)


@pytest.mark.parametrize("keep", [1, 3])
async def test_a_prompt_of_the_hosts_own_beside_a_picture_is_not_taken_for_it(keep: int) -> None:
    store = _KilledStore()
    small = [_AddsAPromptEarly(), _sliding(keep), CompactionThreshold(tokens=15)]
    user = await _user_named("host")
    view = _view(user, store, *"abcd", capabilities=small, run_store=DefaultRunStore())
    for at, posted in enumerate([_ONE, _CAPTIONED, _OTHER_CAPTIONED, _LAST]):
        store.killed = at == 2
        await _run(view, f"r{at}", posted, source=f"r{at - 1}" if at else None)

    asked = {name: content for name, content in _said(store) if name}
    assert asked["u2"] == _OTHER_CAPTIONED["content"]


async def test_a_picture_in_a_whole_history_brings_back_no_prompt_an_edit_replaced() -> None:
    store = _KilledStore()
    steps = ["a", "b", "c", _DOWN, "e", _DOWN, "g"]
    view = _view(await _user_named("editor"), store, *steps, run_store=DefaultRunStore())
    await _run(view, "r0", _ONE)
    await _run(view, "r1", _prompt("u2", "look"), source="r0")
    await _run(view, "r2", _TWO, source="r1")
    await _run(view, "r3", _prompt("u2", "look again"), source="r2")
    await _run(view, "r4", edited := _prompt("u1", "one again"), _NEW, source="r3")
    store.killed = True
    await _run(view, "r5", picture := _prompt("u5", [_image()]), source="r4")
    store.killed = False
    await _run(view, "r6", _LAST, source="r5")

    assert _said(store) == [
        *_told(edited, _NEW),
        ("", "e"),
        *_told(picture, _LAST),
        ("", "g"),
    ]


def _listed(name: str, content: Any) -> ThreadPrompt:
    return ThreadPrompt.of(UserMessage(id=name, content=content))


def test_a_file_prompt_goes_where_the_client_posted_it() -> None:
    logged = [UserMessage(id="b", content="b"), UserMessage(id="d", content="d")]
    sent = [
        _listed("a", [_image()]),
        _listed("b", "b"),
        _listed("c", [_image()]),
        _listed("d", "d"),
        _listed("e", [_image()]),
    ]

    found = with_file_prompts(logged, sent, [])

    assert [(prompt.id, prompt.content) for prompt in found] == [
        ("a", []),
        ("b", "b"),
        ("c", []),
        ("d", "d"),
        ("e", []),
    ]


@pytest.mark.parametrize("content", ["", _captioned("both")], ids=["blank", "captioned"])
def test_only_a_prompt_that_was_a_file_is_put_back(content: Any) -> None:
    assert with_file_prompts([], [_listed("a", content)], []) == ()
