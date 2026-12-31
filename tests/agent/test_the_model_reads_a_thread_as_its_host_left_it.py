from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.messages import (
    BinaryContent,
    CompactionPart,
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai_harness.compaction import SummarizingCompaction

from django_ag_ui.agent.agent_session import AgentSession
from tests.agent.test_resumed_history_through_the_view import _user_named
from tests.agent.test_the_model_reads_nothing_a_prompt_sent_again_cut import _Told

pytestmark = pytest.mark.django_db(transaction=True)

_Row = list[dict[str, Any]]
_TURNS = [("r0", None, "u0", "A0"), ("r1", "r0", "u1", "A1"), ("r2", "r1", "u2", "A2")]
_PAD = "-pad" * 100
_WHOLE = ["u0", "A0", "u1", "A1", "u2", "A2"]

_ends = pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
_logs = pytest.mark.parametrize("logged", [True, False], ids=["logged", "steps-only"])


def _sum_up(messages: list[ModelMessage], _info: Any) -> ModelResponse:
    told = [said for said in _WHOLE if said in str(messages)]
    return ModelResponse(parts=[TextPart(" ".join(["Summary:", *told]))])


def _folds() -> list[Any]:
    """What sums up all but the last message; the padding of an answer makes that worth it."""
    summarizer = SummarizingCompaction(model=FunctionModel(_sum_up), keep_messages=1)
    return [summarizer, CompactionThreshold(tokens=30)]


async def _story(
    turns: Any = _TURNS,
    *,
    logged: bool = True,
    killed: bool = False,
    keep: int | None = None,
    folds: bool = False,
    user: str = "teller",
) -> _Told:
    adds = _folds() if folds else ()
    story = _Told(await _user_named(user), logged=logged, keep=keep, adds=adds)
    for run, source, posted, script in turns:
        ends = killed and run == turns[-1][0]
        await story.turn(run, source, posted, script + _PAD * folds, killed=ends)
    return story


def _said(content: Any) -> str:
    return content.removesuffix(_PAD) if isinstance(content, str) else ""


def _read(story: _Told) -> list[str]:
    return [said.removesuffix(_PAD) for said in story.read()]


def _host(story: _Told, change: Callable[[_Row], _Row]) -> None:
    """Save the thread as a host's own code changes it."""
    held = story.store.rows["t1"]
    story.store.rows["t1"] = replace(held, messages=change([*held.messages]))


def _without(*names: str) -> Callable[[_Row], _Row]:
    return lambda row: [m for m in row if not {m["id"], _said(m.get("content"))} & {*names}]


def _reworded(name: str, text: Any) -> Callable[[_Row], _Row]:
    def change(row: _Row) -> _Row:
        named = lambda m: name in (m["id"], _said(m.get("content")))  # noqa: E731
        return [{**m, "content": text} if named(m) else m for m in row]

    return change


def _summed_up(story: _Told) -> bool:
    return any(
        isinstance(part, CompactionPart) or "Summary:" in str(part)
        for message in story.sent
        for part in message.parts
    )


def _calls(story: _Told) -> tuple[list[str], list[str]]:
    parts = [part for message in story.sent for part in message.parts]
    made = [part.tool_call_id for part in parts if isinstance(part, ToolCallPart)]
    return made, [part.tool_call_id for part in parts if isinstance(part, ToolReturnPart)]


@_ends
@_logs
@pytest.mark.parametrize(
    ("change", "read"),
    [
        (_without("u1"), ["u0", "A0", "A1", "u2", "A2"]),
        (_without("A1"), ["u0", "A0", "u1", "u2", "A2"]),
        (_without("u1", "A1"), ["u0", "A0", "u2", "A2"]),
        (_without("u0"), ["A0", "u1", "A1", "u2", "A2"]),
        (_without("u0", "A0", "u1", "A1"), ["u2", "A2"]),
        (_reworded("u1", "redacted"), ["u0", "A0", "redacted", "A1", "u2", "A2"]),
        (_reworded("A1", "redacted"), ["u0", "A0", "u1", "redacted", "u2", "A2"]),
        (_reworded("A1", ""), ["u0", "A0", "u1", "u2", "A2"]),
    ],
    ids=[
        "a-prompt",
        "an-answer",
        "a-turn",
        "the-first-prompt",
        "two-turns",
        "a-reworded-prompt",
        "a-reworded-answer",
        "an-emptied-answer",
    ],
)
async def test_the_model_reads_what_a_host_left_of_the_thread(
    change: Any, read: list[str], logged: bool, killed: bool
) -> None:
    story = await _story(logged=logged, killed=killed)
    _host(story, change)

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    assert _read(story) == [*read, "u9"]


@_ends
@pytest.mark.parametrize(
    ("change", "read"),
    [
        (_without("u0"), ["A0", "u1", "A1", "u2", "A2", "u9"]),
        (_without("A0"), ["u0", "u1", "A1", "u2", "A2", "u9"]),
        (_reworded("u0", "redacted"), ["redacted", "A0", "u1", "A1", "u2", "A2", "u9"]),
    ],
    ids=["a-prompt", "an-answer", "a-reworded-prompt"],
)
async def test_the_stored_thread_is_read_where_a_summary_may_tell_of_what_changed(
    change: Any, read: list[str], killed: bool
) -> None:
    story = await _story(killed=killed, folds=True)
    assert _summed_up(story)
    # Made without the compaction, which would sum up what this run is sent once more.
    story._view._capabilities, story._view._built_agent = [], None
    _host(story, change)

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    assert not _summed_up(story)
    assert _read(story) == read


@_ends
@pytest.mark.parametrize("folds", [False, True], ids=["whole", "summed-up"])
async def test_a_prompt_a_host_added_is_not_sent_to_the_model(folds: bool, killed: bool) -> None:
    left = await _story(killed=killed, folds=folds)
    changed = await _story(killed=killed, folds=folds, user="other")
    added = {"id": "h1", "role": "user", "content": "from the host"}
    _host(changed, lambda row: [*row[:2], added, *row[2:]])

    for story in (left, changed):
        assert "RUN_FINISHED" in await story.ask("u9", "r2")

    assert _read(changed) == _read(left)
    assert _summed_up(changed) is _summed_up(left) is folds
    assert "from the host" not in str(changed.sent)
    assert "h1" in [message["id"] for message in changed.store.rows["t1"].messages]


async def test_a_prompt_a_host_added_is_left_out_of_the_stored_thread_read_for_a_summary() -> None:
    story = await _story(folds=True)
    story._view._capabilities, story._view._built_agent = [], None
    added = {"id": "h1", "role": "user", "content": "from the host"}
    _host(story, lambda row: [added, *_without("u0")(row)])

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    assert _read(story) == ["A0", "u1", "A1", "u2", "A2", "u9"]


@_ends
@pytest.mark.parametrize("change", [_without("u1", "A1"), _reworded("u1", "redacted")])
@pytest.mark.parametrize("folds", [False, True], ids=["whole", "summed-up"])
async def test_a_call_whose_turn_a_host_changed_keeps_its_result(
    folds: bool, change: Any, killed: bool
) -> None:
    turns = [_TURNS[0], ("r1", "r0", "u1", "note note A1"), _TURNS[2]]
    story = await _story(turns, killed=killed, folds=folds)
    _host(story, change)

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    made, answered = _calls(story)
    assert made == answered
    assert folds or made == ["c1", "c2"]
    assert "u1" not in _read(story)


async def test_a_call_that_a_host_took_out_takes_its_result_where_the_stored_thread_is_read() -> (
    None
):
    turns = [_TURNS[0], ("r1", "r0", "u1", "note A1"), _TURNS[2]]
    story = await _story(turns, folds=True)
    story._view._capabilities, story._view._built_agent = [], None
    _host(story, lambda row: [m for m in _without("u1")(row) if not m.get("toolCalls")])

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    assert _calls(story) == ([], [])
    assert _read(story) == ["u0", "A0", "A1", "u2", "A2", "u9"]


async def test_a_change_stays_followed_by_the_runs_after_the_one_that_read_it() -> None:
    story = await _story()
    _host(story, _without("u1"))
    await story.turn("r3", "r2", "u3", "A3")
    await story.turn("r4", "r3", "u4", "A4")

    assert _read(story) == ["u0", "A0", "A1", "u2", "A2", "u3", "A3", "u4"]


@_logs
@pytest.mark.parametrize("ends", ["FAIL", "note FAIL"])
async def test_a_change_is_followed_where_the_run_after_it_failed(ends: str, logged: bool) -> None:
    story = await _story(logged=logged)
    _host(story, _without("u1"))
    await story.turn("r3", "r2", "u3", ends, killed=True)

    # A run that reached no step has none to resume.
    source = "r2" if ends == "FAIL" else "r3"
    assert "RUN_FINISHED" in await story.ask("u9", source)

    assert _read(story)[:5] == ["u0", "A0", "A1", "u2", "A2"]


@_ends
@_logs
@pytest.mark.parametrize(
    ("change", "source", "row"),
    [
        (_without("u1"), "r2", "u0 A0 A1 u2 A2 u9 A9"),
        (_without("A1"), "r2", "u0 A0 u1 u2 A2 u9 A9"),
        (_reworded("A1", "redacted"), "r2", "u0 A0 u1 redacted u2 A2 u9 A9"),
        (_without("u1"), "r1", "u0 A0 A1 u9 A9"),
        (_without("u1", "A1"), "r1", "u0 A0 u9 A9"),
    ],
    ids=["a-prompt", "an-answer", "a-reworded-answer", "an-older-run", "an-older-runs-turn"],
)
async def test_what_a_host_changed_stays_changed_where_an_earlier_run_is_resumed(
    change: Any, source: str, row: str, logged: bool, killed: bool
) -> None:
    story = await _story(logged=logged)
    _host(story, change)
    await story.turn("r3", "r2", "u3", "FAIL", killed=killed)

    assert "RUN_FINISHED" in await story.ask("u9", source)

    assert story.told() == row
    assert _read(story) == row.split()[:-1]


async def test_a_text_the_host_never_saw_stays_where_an_earlier_run_is_resumed() -> None:
    story = await _story([*_TURNS, ("r3", "r2", "u1*", "A3")])
    _host(story, _reworded("u1", "redacted"))

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    assert story.told() == "u0 A0 u1 A1 u2 A2 u9 A9"
    assert _read(story) == ["u0", "A0", "u1", "A1", "u2", "A2", "u9"]


@pytest.mark.parametrize("again", ["u3", "u2*"], ids=["goes-on", "sends-the-prompt-again"])
async def test_the_stored_thread_is_read_once_and_the_summary_after_it_is_kept(
    again: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    read: list[int] = []
    loaded = AgentSession._loaded

    def counted(session: AgentSession, thread: list[Any]) -> list[ModelMessage]:
        read.append(len(thread))
        return loaded(session, thread)

    story = await _story(folds=True)
    _host(story, _reworded("u2", "redacted"))
    await story.turn("r3", "r2", again, "A3")
    monkeypatch.setattr(AgentSession, "_loaded", counted)
    await story.turn("r4", "r3", "u4", "A4")
    await story.turn("r5", "r4", "u5", "A5")

    assert _summed_up(story)
    assert read == []


async def test_a_prompt_the_client_sends_again_is_read_as_it_sends_it() -> None:
    story = await _story()
    _host(story, _reworded("u2", "redacted"))

    assert "RUN_FINISHED" in await story.ask("u2*", "r2")

    assert _read(story) == ["u0", "A0", "u1", "A1", "u2 edited"]


@pytest.mark.parametrize(
    ("change", "read"),
    [
        (_without("u0"), ["A0", "u1 edited"]),
        (_reworded("A0", "redacted"), ["u0", "redacted", "u1 edited"]),
        (_without("u2"), ["u0", "A0", "u1 edited"]),
    ],
    ids=["ahead-of-it", "an-answer-ahead", "after-it"],
)
@pytest.mark.parametrize("folds", [False, True], ids=["whole", "summed-up"])
async def test_an_edit_of_an_earlier_prompt_reads_what_the_host_left_ahead_of_it(
    folds: bool, change: Any, read: list[str]
) -> None:
    story = await _story(folds=folds)
    story._view._capabilities, story._view._built_agent = [], None
    _host(story, change)

    assert "RUN_FINISHED" in await story.ask("u1*", "r2")

    assert _read(story) == read


async def test_a_reworded_prompt_keeps_the_picture_sent_with_it() -> None:
    story = await _story([("r0", None, "u0!", "A0"), _TURNS[1]])
    prompt = story.store.rows["t1"].messages[0]
    said = {"type": "text", "text": "redacted"}
    _host(story, _reworded(prompt["id"], [said, *prompt["content"]]))

    assert "RUN_FINISHED" in await story.ask("u9", "r1")

    first = next(p for m in story.sent for p in m.parts if isinstance(p, UserPromptPart))
    assert first.content[0] == "redacted"
    assert [isinstance(one, BinaryContent) for one in first.content[1:]] == [True]


async def test_of_two_answers_that_say_the_same_the_one_of_the_turn_is_taken_out() -> None:
    turns = [("r0", None, "u0", "Yes"), ("r1", "r0", "u1", "Yes"), ("r2", "r1", "u2", "Yes")]
    story = await _story(turns)
    second = [m for m in story.store.rows["t1"].messages if m["role"] == "assistant"][1]
    _host(story, _without(second["id"]))

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    assert _read(story) == ["u0", "Yes", "u1", "u2", "Yes", "u9"]


@_ends
async def test_an_answer_stays_where_the_host_took_out_one_that_said_the_same(killed: bool) -> None:
    story = await _story([("r0", None, "u0", "Yes"), ("r1", "r0", "u1", "Yes")], killed=killed)
    first = next(m for m in story.store.rows["t1"].messages if m["role"] == "assistant")
    _host(story, _without(first["id"], "u1"))

    assert "RUN_FINISHED" in await story.ask("u9", "r1")

    assert story.told() == "u0 Yes u9 A9"
    assert _read(story) == ["u0", "Yes", "u9"]


@_ends
@pytest.mark.parametrize("change", ["taken-out", "reworded"])
async def test_a_changed_answer_that_was_summed_up_is_not_taken_for_a_later_one_that_says_the_same(
    change: str, killed: bool
) -> None:
    turns = [("r0", None, "u0", "OK"), ("r1", "r0", "u1", "OK"), ("r2", "r1", "u2", "OK")]
    story = await _story(turns, folds=True, killed=killed)
    first = next(m["id"] for m in story.store.rows["t1"].messages if m["role"] == "assistant")
    _host(story, _without(first) if change == "taken-out" else _reworded(first, "No"))
    story._view._capabilities, story._view._built_agent = [], None

    assert "RUN_FINISHED" in await story.ask("u9", "r2")

    left = [] if change == "taken-out" else ["No"]
    assert _read(story) == ["u0", *left, "u1", "OK", "u2", "OK", "u9"]
    assert not _summed_up(story)


@_ends
@_logs
@pytest.mark.parametrize("keep", [None, 1, 3])
@pytest.mark.parametrize("script", ["note FAIL", "note note FAIL"])
async def test_no_later_turn_goes_where_a_host_took_out_the_first_prompt(
    script: str, keep: int | None, logged: bool, killed: bool
) -> None:
    turns = [("r0", None, "u0", script), ("r1", "r0", "u1", "note FAIL")]
    story = await _story(turns, keep=keep, logged=logged, killed=killed)
    _host(story, _without("u0"))
    for run, source, posted in [("r2", "r1", "u2"), ("r3", "r2", "u3"), ("r4", "r3", "u4")]:
        story.store.killed = False
        await story.turn(run, source, posted, "note note FAIL")

    assert "RUN_FINISHED" in await story.ask("u9", "r4")

    left = story.told().split()
    assert [said for said in left if said.startswith("u")] == ["u1", "u2", "u3", "u4", "u9"]
    made, answered = _calls(story)
    assert made == answered


@_logs
@pytest.mark.parametrize(
    ("change", "posted", "left"),
    [
        pytest.param(_reworded("u1", "No"), "u1 u3", "u0 A0 u1 note A1 u3 A3", id="reworded"),
        pytest.param(_without("u1"), "u1*", "u0 A0 u1* A3", id="taken-out"),
    ],
)
async def test_a_prompt_the_host_changed_is_the_clients_where_an_earlier_run_is_sent_it_again(
    change: Callable[[_Row], _Row], posted: str, left: str, logged: bool
) -> None:
    turns = [("r0", None, "u0", "A0"), ("r1", "r0", "u1", "note A1"), ("r2", "r1", "u2", "A2")]
    story = await _story(turns, logged=logged)
    _host(story, change)

    await story.turn("r3", "r1", posted, "A3")

    assert story.told() == left


@pytest.mark.parametrize("source", ["r1", "r2", "r3"])
@pytest.mark.parametrize("said", ["u1", "A1"])
async def test_a_text_the_host_reworded_twice_is_read_as_it_was_left(
    said: str, source: str
) -> None:
    story = await _story([("r0", None, "u0", "A0"), ("r1", "r0", "u1", "A1")])
    rows = story.store.rows["t1"].messages
    name = next(m["id"] for m in rows if m.get("content") == said)
    for run, came, text in [("r2", "r1", "No"), ("r3", "r2", "Nor")]:
        _host(story, _reworded(name, text))
        await story.turn(run, came, run.replace("r", "u"), "A")

    await story.ask("u9", source)

    left = ["Nor" if one == said else one for one in ("u0", "A0", "u1", "A1")]
    assert _read(story)[:4] == left
