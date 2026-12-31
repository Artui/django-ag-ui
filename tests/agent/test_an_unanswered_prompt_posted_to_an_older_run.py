from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import AssistantMessage, ReasoningMessage, UserMessage
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
)
from pydantic_ai.models.function import FunctionModel

from django_ag_ui.agent.compacted_away_turn import compacted_away_turn
from django_ag_ui.agent.held_by import held_by
from django_ag_ui.agent.is_compacted import is_compacted
from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_note_of_a_run_killed_before_its_save import _shape
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _LOSING,
    _STRATEGIES,
    _asked,
    _copying,
    _ids,
    _sliding,
    _Thread,
    _thread,
)
from tests.agent.test_agui_view import _drain, _post
from tests.agent.test_resumed_history_through_the_view import _body, _prompts, _user
from tests.agent.without_thread_copies import LOGS, without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)

_KEEPS = pytest.mark.parametrize("keep", [1, 3, 50])


async def _failed(name: str, strategy: Any, *, source: str | None = "m1") -> _Thread:
    """A thread whose second prompt got no answer, as when the provider was down."""
    thread = await _thread(name, strategy)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source=source, fails=True, notes=[])
    return thread


async def _error(thread: _Thread, source: str, posted: list[dict[str, Any]]) -> str:
    """What the refused post of ``posted`` to ``source`` says, which runs and stores nothing."""
    before, calls = thread.row, len(thread.seen)
    thread.begins(notes=[])
    answer = await thread._view(_post(_body(posted, run_id="refused")), resume_from=source)
    body = str(await _drain(answer))
    assert "RUN_ERROR" in body
    assert (thread.row, len(thread.seen)) == (before, calls)
    return body


def _refusal(name: str) -> str:
    return (
        f"Message {name} was compacted out of the history this run resumes,"
        " so it can no longer be edited or regenerated."
    )


@_KEEPS
@_STRATEGIES
@pytest.mark.parametrize("source", ["m1", None], ids=["resumed", "replaced-the-thread"])
@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
async def test_the_whole_thread_posted_with_a_new_prompt_is_stored_in_order(
    killed: bool, source: str | None, strategy: Any, keep: int
) -> None:
    thread = await _failed("poster", strategy(keep), source=source)
    posted = [*thread.row, _user("m3", "m3")]
    await thread.turn("m3", source="m1", posted=posted, killed=killed)

    assert [_prompts(sent) for sent in thread.seen[2:3]] == [["m1", "m2", "m3"]]
    await thread.turn("m4", source="m3", notes=[])
    assert _asked(thread) == [(name, name) for name in ("m1", "m2", "m3", "m4")]
    # Only the history held the answer of a run the thread no longer had, until a compaction.
    if source or not killed or keep == 50:
        assert [m["role"] for m in thread.row[:4]] == ["user", "assistant", "user", "user"]


@_KEEPS
@_STRATEGIES
@pytest.mark.parametrize(
    ("posted", "stored"),
    [
        (["m2", "m3"], ["m1", "m2", "m3", "m4"]),
        (["m5", "m2", "m3"], ["m1", "m5", "m2", "m3", "m4"]),
    ],
    ids=["drops-the-one-after-it", "behind-a-new-one"],
)
async def test_a_killed_run_stores_unanswered_prompts_as_a_saved_one_does(
    posted: list[str], stored: list[str], strategy: Any, keep: int
) -> None:
    rows = []
    for killed in (False, True):
        thread = await _thread(f"poster-{killed}", strategy(keep))
        await thread.turn("m1", notes=[])
        two = [_user("m2", "m2"), _user("m2b", "m2b")]
        await thread.turn("m2", source="m1", posted=two, fails=True, notes=[])
        turn = [_user(name, name) for name in posted]
        await thread.turn("m3", source="m1", posted=turn, killed=killed)
        await thread.turn("m4", source="m3", notes=[])
        rows.append(thread.row)
        assert _ids(thread) == stored
    assert _shape(rows[1]) == _shape(rows[0])


@LOGS
@_STRATEGIES
async def test_an_unanswered_prompt_of_another_branch_goes_from_a_killed_runs_thread(
    strategy: Any, copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)
    thread = await _failed("poster", strategy())
    await thread.turn(
        "m3", source="m1", posted=[*thread.row, _user("m3", "m3")], fails=True, notes=[]
    )
    posted = [_user("m3", "m3"), _user("m4", "m4")]
    await thread.turn("m4", source="m1", posted=posted, killed=True)
    await thread.turn("m5", source="m4", notes=[])

    other = [] if copied else ["m2"]
    assert _ids(thread) == ["m1", *other, "m3", "m4", "m5"]


async def test_a_prompt_two_killed_runs_were_sent_stays_ahead_of_what_followed_it() -> None:
    thread = await _failed("poster", _sliding(50))
    first, second = ([_user("m2", "m2"), _user(name, name)] for name in ("m3", "m4"))
    await thread.turn("m3", source="m1", posted=first, killed=True)
    await thread.turn("m4", source="m3", posted=second, killed=True)
    await thread.turn("m5", source="m4", notes=[])

    assert _ids(thread) == ["m1", "m2", "m3", "m4", "m5"]


@pytest.mark.parametrize("keep", [1, 50], ids=["compacted", "whole"])
async def test_an_answered_prompt_posted_between_new_ones_to_an_older_killed_run(keep: int) -> None:
    thread = await _thread("poster", _sliding(keep))
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    posted = [_user(name, name) for name in ("m5", "m2", "m3")]
    await thread.turn("m3", source="m1", posted=posted, killed=True)
    await thread.turn("m4", source="m3", notes=[])

    said = [m.get("content") for m in thread.row]
    assert said[:5] == ["m1", "Answer 1.", "m5", "m2", "m3"]


async def test_the_turn_of_a_killed_run_stays_ahead_of_a_prompt_it_never_read() -> None:
    thread = await _failed("poster", _sliding(50))
    shown = thread.row
    await thread.turn("k", source="m1", killed=True)
    await thread.turn("m3", source="k", posted=[*shown, _user("m3", "m3")], notes=[])

    assert _prompts(thread.seen[-1]) == ["m1", "k", "m2", "m3"]
    assert _ids(thread) == ["m1", "k", "m2", "m3"]
    roles = ["user", "assistant", "user", "assistant", "tool", "assistant"]
    assert [m["role"] for m in thread.row] == [*roles, "user", "user", "assistant"]


@_LOSING
async def test_only_the_prompt_a_compaction_dropped_unrecorded_is_refused(
    strategy: Any,
) -> None:
    thread = await _thread("editor", strategy())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2")
    await thread.turn("m4", source="m3", fails=True, notes=[])

    await saved_by_an_older_release()
    assert _refusal("m2") in await _error(thread, "m3", [_user("m2", "edited")])
    await thread.turn("m5", source="m3", posted=[*thread.row, _user("m5", "m5")], notes=[])
    assert is_compacted(thread.seen[-1])
    assert _asked(thread) == [(f"m{n}", f"m{n}") for n in range(1, 6)]


async def test_a_prompt_the_run_read_with_a_later_one_can_be_edited() -> None:
    thread = await _thread("editor", _sliding(50))
    await thread.turn("m1", notes=[])
    both = [_user("m2", "m2"), _user("m3", "m3")]
    await thread.turn("m3", source="m1", posted=both, notes=[])

    await thread.turn("m4", source="m3", posted=[_user("m2", "edited")], notes=[])

    assert _asked(thread) == [("m1", "m1"), ("m2", "edited")]


@pytest.mark.parametrize("said", ["ok", None], ids=["answered-alike", "answered-apart"])
async def test_a_prompt_answered_after_the_run_is_asked_again(said: str | None) -> None:
    async def alike(_messages: Any, _info: Any) -> Any:
        yield said

    options = {"model": FunctionModel(stream_function=alike)} if said else {}
    thread = await _thread("editor", _sliding(), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m1", posted=[_user("m2", "edited")], notes=[])

    assert _asked(thread) == [("m1", "m1"), ("m2", "edited")]
    assert [m["role"] for m in thread.row] == ["user", "assistant"] * 2


@_STRATEGIES
async def test_a_compacted_run_the_thread_does_not_hold_still_refuses_the_prompt(
    strategy: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    without_thread_copies(monkeypatch)
    thread = await _failed("poster", strategy())
    await thread.turn("k", source="m1", killed=True)
    assert _ids(thread) == ["m1", "m2"]

    posted = [*thread.row, _user("m3", "m3")]
    assert _refusal("m2") in await _error(thread, "k", posted)


@_STRATEGIES
async def test_a_prompt_that_a_killed_run_replaced_is_a_new_one_when_posted_to_it(
    strategy: Any,
) -> None:
    thread = await _failed("poster", strategy())
    shown = thread.row
    await thread.turn("k", source="m1", killed=True)
    assert _ids(thread) == ["m1", "k"]

    await thread.turn("m3", source="k", posted=[*shown, _user("m3", "m3")], notes=[])

    assert _prompts(thread.seen[-1])[-2:] == ["m2", "m3"]
    assert _ids(thread) == ["m1", "k", "m2", "m3"]


async def test_a_dropped_prompt_is_refused_once_the_summary_is_gone_too() -> None:
    thread = await _thread("editor", _copying())
    await thread.turn("m0", notes=[])
    await thread.turn("m1", source="m0")
    await thread.turn("m2", source="m1", killed=True)
    await thread.turn("m3", source="m2", killed=True, notes=[])
    await saved_by_an_older_release()
    again = [_user("m2", "m2")]
    await thread.turn("k", source="m3", posted=again, killed=True, notes=[])

    assert not is_compacted(thread.seen[-1])
    await saved_by_an_older_release()
    refused = await _error(thread, "k", [_user("m1", "edited")])
    assert "Message m1 is not named in the history this run resumes," in refused


def test_a_compacted_run_told_only_by_its_words_is_not_placed_by_them() -> None:
    history: list[ModelMessage] = [
        ModelRequest(parts=[CompactionPart(content="note")]),
        ModelResponse(parts=[TextPart("ok")], run_id="k"),
    ]
    asked, new = UserMessage(id="m2", content="m2"), UserMessage(id="m3", content="m3")
    first = [UserMessage(id="m1", content="m1"), AssistantMessage(id="a1", content="ok")]

    assert compacted_away_turn(history, [*first, asked], [asked, new]) == _refusal("m2")


def test_a_run_that_only_thought_is_told_by_what_it_thought() -> None:
    run: list[ModelMessage] = [ModelResponse(parts=[ThinkingPart("hm")], run_id="k")]
    thought, other = (ReasoningMessage(id=text, content=text) for text in ("hm", "well"))

    assert held_by(run, [UserMessage(id="m1", content="hm"), other, thought]) == {"thought"}
    assert held_by(run, [other]) == set()
