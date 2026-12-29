from __future__ import annotations

import base64
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest
from ag_ui.core import (
    AssistantMessage,
    FunctionCall,
    ImagePart,
    InputContentDataSource,
    Message,
    ReasoningMessage,
    ResumeEntry,
    RunAgentInput,
    RunStartedEvent,
    ToolCall,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.logged_thread import logged_thread
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.agent.utils import queued_record


def _user(name: str, text: str | None = None, *, shown: bytes | None = None) -> UserMessage:
    if shown is None:
        return UserMessage(id=name, content=text or name)
    data = base64.b64encode(shown).decode()
    source = InputContentDataSource(value=data, mime_type="image/png")
    return UserMessage(id=name, content=[ImagePart(source=source)])


def _answer(name: str) -> AssistantMessage:
    return AssistantMessage(id=name, content=name)


def _call(name: str) -> AssistantMessage:
    call = ToolCall(id=name, function=FunctionCall(name="draw", arguments="{}"))
    return AssistantMessage(id=f"of-{name}", tool_calls=[call])


def _input(messages: Sequence[Message], **said: Any) -> RunAgentInput:
    empty = {"state": None, "tools": [], "context": [], "forwarded_props": None}
    return RunAgentInput(
        **{"thread_id": "t1", "run_id": "r", "messages": [*messages], **empty, **said}
    )


def _log(
    parent: str | None,
    thread: Sequence[Message],
    posted: Sequence[Message],
    *,
    queued: bool = False,
    **said: Any,
) -> list[dict[str, Any]]:
    """What a run on ``thread`` logs first: the messages ``posted`` less those that are a file."""
    told = [message for message in posted if not isinstance(message.content, list)]
    start = RunStartedEvent(
        thread_id="t1", run_id="r", parent_run_id=parent, input=_input(told, **said)
    )
    whole = _input(posted).model_dump(mode="json", by_alias=True)
    return [
        *([queued_record({"input": whole})] if queued else []),
        start.model_dump(mode="json", by_alias=True, exclude_none=True),
        ThreadBeforeRun.entry(thread),
    ]


def _made(name: str) -> list[dict[str, Any]]:
    return [
        {"type": "TOOL_CALL_START", "toolCallId": name, "toolCallName": "draw"},
        {"type": "TOOL_CALL_END", "toolCallId": name},
    ]


class _Runs:
    """Run logs and snapshots that hold nothing but their order, and tell what was asked."""

    def __init__(self, logs: dict[str, list[dict[str, Any]]]) -> None:
        self._logs = logs
        self.read_of: list[str] = []
        self.asked_for: list[str] = []

    async def read(self, run: str, *, request: Any, limit: int | None = None) -> list[Any]:
        assert len(self.read_of) < 20
        self.read_of.append(run)
        return [SimpleNamespace(event=event) for event in self._logs.get(run, ())][:limit]

    async def list_runs(self, *, conversation_id: str) -> list[Any]:
        self.asked_for.append(conversation_id)
        return [SimpleNamespace(run_id=run) for run in self._logs]

    async def latest_snapshot(self, *, run_id: str) -> Any:
        self.asked_for.append(run_id)
        return SimpleNamespace(messages=[], parent_run_id=None)


async def _said(
    logs: dict[str, list[dict[str, Any]]],
    row: Sequence[Message] | None = None,
    *,
    saved_by: str | None = "r0",
) -> tuple[LoggedThread | None, _Runs]:
    """What is made of the last of ``logs``, and what else had to be read for it."""
    runs = _Runs(logs)
    logged = await logged_thread(
        runs,
        [*logs][-1],
        steps=runs,
        history=[],
        posted=[_user("next")],
        row=row,
        saved_by=saved_by,
        thread_id="t1",
        request=None,
    )
    return logged, runs


async def test_the_log_of_a_run_of_another_thread_says_nothing() -> None:
    logs = {"r1": _log("r0", [_user("u1")], [_user("u1")], thread_id="t2")}

    assert (await _said(logs, [_user("u0")]))[0] is None


_AGAIN = [_answer("a1"), _user("u1", "edited")]
_THOUGHT = ReasoningMessage(id="t1", content="thought")
_FILE = _user("u0", shown=b"zero")


@pytest.mark.parametrize(
    ("posted", "resume", "left"),
    [
        pytest.param([_user("u1", "edited")], None, {"a1"}, id="asked-again"),
        pytest.param([_user("u1", "edited"), _answer("x")], None, {"a1"}, id="with-more-after-it"),
        pytest.param(
            [_user("u1", "edited")],
            [ResumeEntry(interrupt_id="c1", status="resolved")],
            set(),
            id="beside-an-approval",
        ),
        pytest.param(
            [_user("u1", "edited"), ToolMessage(id="t", tool_call_id="c1", content="blue")],
            None,
            set(),
            id="beside-an-answer",
        ),
    ],
)
async def test_what_a_compaction_left_of_a_prompt_asked_again_is_told_apart(
    posted: list[Message], resume: list[ResumeEntry] | None, left: set[str]
) -> None:
    thread = [_answer("a1"), *posted]
    logs = {
        "r0": _log(None, [_user("u1")], [_user("u1")]),
        "r1": _log("r0", thread, posted, resume=resume),
    }

    logged, _ = await _said(logs, [_user("u1")])

    assert logged is not None
    assert logged.left == left


async def test_only_the_last_prompt_of_a_turn_leaves_an_answer_behind() -> None:
    posted = [_user("u1", "edited"), _user("u2", "edited")]
    logs = {
        "r0": _log(None, [_user("u1"), _answer("a1"), _user("u2")], [_user("u2")]),
        "r1": _log("r0", [_answer("a1"), *posted], posted),
    }

    logged, _ = await _said(logs, [_user("u1"), _user("u2")])

    assert logged is not None
    assert logged.left == set()


@pytest.mark.parametrize(
    ("parent", "thread", "posted", "row", "saved_by"),
    [
        pytest.param(None, _AGAIN, _AGAIN[1:], None, None, id="follows-none"),
        pytest.param(None, [_THOUGHT, *_AGAIN], [], None, None, id="thought-before-any-save"),
        pytest.param(None, [_AGAIN[1], _user("u2")], [_user("u2")], [_user("u1")], "r0", id="edit"),
        pytest.param("r0", [*_AGAIN, _answer("x")], [_answer("x")], [], "r0", id="no-prompt"),
        pytest.param(
            "r0",
            [_FILE, _answer("a0"), _user("u1")],
            [_user("u1")],
            [_answer("a0")],
            "r0",
            id="file",
        ),
    ],
)
async def test_the_log_of_a_run_is_read_alone_where_no_other_can_tell_more(
    parent: str | None,
    thread: list[Message],
    posted: list[Message],
    row: list[Message] | None,
    saved_by: str | None,
) -> None:
    logs = {"r1": [*_log(parent, thread, posted), *_made("c1")]}

    logged, runs = await _said(logs, row, saved_by=saved_by)

    assert logged is not None
    assert runs.read_of == ["r1"]


@pytest.mark.parametrize(
    ("parent", "called", "row", "saved_by", "noted"),
    [
        pytest.param(None, ["c1"], [_user("u1")], "r0", ["c1"], id="a-call-the-row-lacks"),
        pytest.param(None, ["c1"], [_user("u1"), _call("c1")], "r0", [], id="one-it-has"),
        pytest.param("r1", ["c1"], [_user("u1")], "r0", [], id="after-a-run"),
        pytest.param(None, [], [_user("u1")], "r0", [], id="no-call"),
        pytest.param(None, ["c1"], None, None, [], id="nothing-saved"),
    ],
)
async def test_the_steps_of_a_run_between_are_sought_where_the_log_names_none(
    parent: str | None,
    called: list[str],
    row: list[Message] | None,
    saved_by: str | None,
    noted: list[str],
) -> None:
    thread = [_user("u1"), *map(_call, called), _user("u2")]
    logs = {
        "r0": _log(None, [_user("u1")], [_user("u1")]),
        "r1": [*_log("r0", [_user("u1")], []), *_made("c1")],
        "r2": [*_log(parent, thread, [_user("u2")]), *_made("c2")],
    }

    logged, runs = await _said(logs, row, saved_by=saved_by)

    assert logged is not None
    assert [call.id for message in logged.noted for call in message.tool_calls] == noted
    assert runs.asked_for == (["t1"] if noted else [])


_OLD, _NEW = _user("u1", shown=b"old"), _user("u1", shown=b"new")
_RATED = _OLD.model_copy(update={"metadata": {"rated": 5}})
_NEXT = [_answer("a1"), _user("u2")]


@pytest.mark.parametrize(
    ("row", "first", "last", "posted", "queued", "sought"),
    [
        pytest.param([_NEW], _OLD, [_NEW], [_NEW], False, [], id="saved-as-it-was-sent-again"),
        pytest.param([_RATED], _OLD, [_OLD, *_NEXT], [_NEXT[1]], False, [], id="rated"),
        pytest.param([_OLD], _OLD, [_NEW, *_NEXT], [_NEXT[1]], False, ["r1"], id="edited"),
        pytest.param([_OLD], _OLD, [_NEW], [_NEW], False, ["r1"], id="sent-with-another-file"),
        pytest.param([_OLD], _OLD, [_NEW], [_NEW], True, [], id="kept-by-the-queue"),
    ],
)
async def test_the_file_of_a_prompt_is_sought_only_where_nothing_nearer_has_it(
    row: list[Message],
    first: Message,
    last: list[Message],
    posted: list[Message],
    queued: bool,
    sought: list[str],
) -> None:
    logs = {
        "r0": _log(None, [first], [first]),
        "r1": _log("r0", last[:1], last[:1]),
        "r2": [*_log("r1", last, posted, queued=queued), *_made("c1")],
    }

    _, runs = await _said(logs, row)

    assert runs.asked_for == sought


async def test_a_prompt_that_the_run_itself_was_sent_is_not_one_edited_before_it() -> None:
    logs = {
        "r0": _log(None, [_user("u1")], [_user("u1")]),
        "r1": _log("r0", [_user("u1", "edited")], [_user("u1", "edited")]),
    }

    logged, _ = await _said(logs, [_user("u1")])

    assert logged is not None
    assert logged.edited == set()


async def test_runs_that_name_each_other_as_the_one_before_are_each_read_once() -> None:
    thread = [_user("u1", "edited"), _user("u2")]
    logs = {
        "r1": _log("r2", thread[:1], thread[:1]),
        "r2": [*_log("r1", thread, [_user("u2")]), *_made("c1")],
    }

    logged, _ = await _said(logs, [_user("u1")])

    assert logged is not None
    assert not logged.continues_row


async def test_a_prompt_that_was_only_a_file_is_of_the_turn_it_was_posted_in() -> None:
    posted = [_user("u2", shown=b"two"), _user("u3")]
    logs = {"r1": _log("r0", [_user("u1"), _answer("a1"), *posted], posted)}

    logged, _ = await _said(logs, [_user("u1"), _answer("a1")])

    assert logged is not None
    assert logged.turn == {"u2", "u3"}


@pytest.mark.parametrize("failed", [True, False])
async def test_a_thought_that_a_failed_run_did_not_save_is_not_one_a_host_took_out(
    failed: bool,
) -> None:
    thought = [
        {"type": "REASONING_MESSAGE_START", "messageId": "t1", "role": "reasoning"},
        {"type": "REASONING_MESSAGE_CONTENT", "messageId": "t1", "delta": "thought"},
        {"type": "REASONING_MESSAGE_END", "messageId": "t1"},
    ]
    ended = [{"type": "RUN_ERROR", "message": "boom"}] if failed else []
    u1, u2 = _user("u1"), _user("u2")
    logs = {
        "r0": [*_log(None, [u1], [u1]), *thought, *ended],
        "r1": _log("r0", [u1, _THOUGHT, u2], [u2]),
    }

    logged, _ = await _said(logs, [u1])

    assert logged is not None
    assert logged.removed == (set() if failed else {"t1"})
