from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred
from pydantic_ai.models.function import DeltaToolCall

from tests.agent.test_a_note_of_a_run_killed_before_its_save import _DyingStepStore
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _sliding,
    _summarizing,
    _Thread,
)
from tests.agent.test_agui_view import _drain, _post
from tests.agent.test_resumed_history_through_the_view import _body, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_CALL = "ask-1"


def _question() -> str:
    raise CallDeferred(kind="question")


def _approval(ctx: RunContext[Any]) -> str:
    if not ctx.tool_call_approved:
        raise ApprovalRequired
    return "done"


class _AskingThread(_Thread):
    """A thread whose model calls a tool that leaves the run waiting, when told to ask."""

    def __init__(self, user: Any, *, ask: Any, **options: Any) -> None:
        self.asks = False
        toolsets = [FunctionToolset([self._look, ask])]
        options = {"step_store": self._opened, **options}
        super().__init__(user, _sliding(), toolsets=toolsets, **options)
        self.ask_name = ask.__name__
        self.call = _CALL

    def _opened(self, request: Any) -> _DyingStepStore:
        self.steps = _DyingStepStore(request)
        return self.steps

    async def _stream(self, messages: Any, info: Any) -> Any:
        self.steps.gone = self._fails and not self._notes
        if self.asks:
            self.asks = False
            yield {0: DeltaToolCall(self.ask_name, "{}", tool_call_id=self.call)}
            return
        async for delta in super()._stream(messages, info):
            yield delta

    async def send(
        self,
        name: str,
        posted: list[dict[str, Any]],
        source: str | None = None,
        *,
        resume: list[dict[str, Any]] | None = None,
        killed: bool = False,
        looks: bool = False,
        note: str | None = None,
        fails: bool = False,
    ) -> int:
        """Post to run ``name``, which calls the other tool first where it ``looks``."""
        notes = [() if note is None else (note,)] if looks else []
        self.begins(killed=killed, fails=fails, notes=notes)
        extra = {} if source is None else {"resume_from": source}
        body = _body(posted, run_id=name)
        if resume is not None:
            body = body[:-1] + b', "resume": ' + _json(resume) + b"}"
        response = await self._view(_post(body), **extra)
        if response.status_code == 200:
            await _drain(response)
        self.begins()
        return response.status_code


def _json(value: Any) -> bytes:
    return json.dumps(value).encode()


def _shape(row: list[dict[str, Any]]) -> list[str]:
    shape = []
    for message in row:
        if message["role"] == "tool":
            shape.append(f"result:{message['toolCallId']}")
        elif message.get("toolCalls"):
            shape.append("call:" + ",".join(call["id"] for call in message["toolCalls"]))
        elif message["role"] == "user":
            shape.append(f"{message['id']}:{message['content']}")
        else:
            shape.append(message["role"])
    return shape


_CAPABILITIES = {
    "none": lambda: [],
    "sliding-1": lambda: [_sliding(1), CompactionThreshold(tokens=60)],
    "sliding-3": lambda: [_sliding(3), CompactionThreshold(tokens=60)],
    "summarizing-1": lambda: [_summarizing(1), CompactionThreshold(tokens=60)],
    "copying-1": lambda: [_copying(1), CompactionThreshold(tokens=60)],
    "copying-50": lambda: [_copying(50), CompactionThreshold(tokens=60)],
}


def _options(capabilities: str, run_store: bool) -> dict[str, Any]:
    options: dict[str, Any] = {"capabilities": _CAPABILITIES[capabilities]()}
    return options if run_store else {**options, "run_store": None}


def _answer(ask: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
    """What a client posts to answer the call, as messages and as ``resume`` entries."""
    if ask is _question:
        return [{"id": "res", "role": "tool", "toolCallId": _CALL, "content": "blue"}], None
    approved = {"interruptId": f"int-{_CALL}", "status": "resolved", "payload": {"approved": True}}
    return [], [approved]


async def _stored(thread: _AskingThread) -> list[str]:
    """The stored thread, which the server takes back when a client posts all of it."""
    stored = thread.row
    ids = [message["id"] for message in stored]
    assert len(ids) == len(set(ids))
    assert await thread.send("w", [*stored, _user("w", "w")]) == 200, _shape(stored)
    return _shape(stored)


_ANSWERED = [f"call:{_CALL}", "n:n", f"result:{_CALL}", "assistant", "z:z", "assistant"]


@pytest.mark.parametrize("killed", [False, True], ids=["answer-saved", "answer-killed"])
@pytest.mark.parametrize("run_store", [True, False], ids=["run-store", "step-store-only"])
@pytest.mark.parametrize("ask", [_question, _approval], ids=["question", "approval"])
@pytest.mark.parametrize("capabilities", list(_CAPABILITIES))
async def test_a_resume_after_a_branch_keeps_the_answered_call_and_its_prompt(
    capabilities: str, ask: Any, run_store: bool, killed: bool
) -> None:
    thread = _AskingThread(await _user_named("asker"), ask=ask, **_options(capabilities, run_store))
    result, resume = _answer(ask)

    assert await thread.send("m1", [_user("m1", "m1")]) == 200
    thread.asks = True
    assert await thread.send("m2", [_user("m2", "m2")], "m1") == 200
    assert _shape(thread.row)[-1] == f"call:{_CALL}"
    posted = [_user("m1", "m1 edited"), _user("n", "n"), *result]
    assert await thread.send("r0", posted, "m2", resume=resume, killed=killed) == 200
    assert await thread.send("r1", [_user("n", "n")], "m1") == 200
    assert await thread.send("r2", [_user("z", "z")], "r0") == 200

    first = "m1:m1" if killed and not run_store else "m1:m1 edited"
    expected = [first, "assistant", "m2:m2", *_ANSWERED]
    if ask is _approval and run_store:
        # The run's log shows the edit, which cuts what followed the old text from its history.
        expected = [first, "n:n", "assistant", "z:z", "assistant"]
    assert await _stored(thread) == expected


@pytest.mark.parametrize("run_store", [True, False], ids=["run-store", "step-store-only"])
@pytest.mark.parametrize("ask", [_question, _approval], ids=["question", "approval"])
async def test_the_answered_call_follows_its_prompt_that_a_branch_asked_again(
    ask: Any, run_store: bool
) -> None:
    thread = _AskingThread(await _user_named("asker"), ask=ask, **_options("none", run_store))
    result, resume = _answer(ask)

    assert await thread.send("m1", [_user("m1", "m1")]) == 200
    thread.asks = True
    assert await thread.send("m2", [_user("m2", "m2")], "m1") == 200
    assert await thread.send("r0", [_user("n", "n"), *result], "m2", resume=resume) == 200
    assert await thread.send("r1", [_user("m2", "m2")], "m1") == 200
    assert await thread.send("r2", [_user("y", "y"), _user("n", "n")], "r1") == 200
    assert await thread.send("r3", [_user("z", "z")], "r0") == 200

    asked, *rest = _ANSWERED
    between = [] if run_store else ["assistant", "y:y"]
    expected = ["m1:m1", "assistant", "m2:m2", asked, *between, *rest]
    assert await _stored(thread) == expected


@pytest.mark.parametrize("note", [None, "a note"])
@pytest.mark.parametrize("capabilities", ["sliding-1", "sliding-3"])
async def test_a_result_is_dropped_where_an_edit_cut_its_call(
    capabilities: str, note: str | None
) -> None:
    """The edit of m2 removes the turn of the call, and the killed run that answered it."""
    options = _options(capabilities, True)
    thread = _AskingThread(await _user_named("asker"), ask=_question, **options)

    assert await thread.send("m1", [_user("m1", "m1")]) == 200
    thread.asks, thread.call = True, "ask-0"
    assert await thread.send("m2", [_user("m2", "m2")], "m1") == 200
    first = {"id": "res-0", "role": "tool", "toolCallId": "ask-0", "content": "red"}
    assert await thread.send("r0", [first], "m2", looks=True) == 200
    thread.asks, thread.call = True, _CALL
    assert await thread.send("m3", [_user("m3", "m3")], "r0") == 200
    result, _ = _answer(_question)
    assert (
        await thread.send("r1", result, "m3", killed=True, looks=True, fails=True, note=note) == 200
    )
    assert await thread.send("r2", [_user("m2", "m2 edited")], "r1") == 200
    assert await _stored(thread) == ["m1:m1", "assistant", "m2:m2 edited", "assistant"]


async def test_an_edit_of_the_asking_prompt_drops_its_call_after_a_run_that_failed() -> None:
    """The answering run is sent the failed run's result too, which answers nothing it asked."""
    options = _options("none", True)
    thread = _AskingThread(await _user_named("asker"), ask=_question, **options)
    result, _ = _answer(_question)

    assert await thread.send("m1", [_user("m1", "m1")], looks=True, fails=True) == 200
    thread.asks = True
    assert await thread.send("m2", [_user("m2", "m2")], "m1") == 200
    before = ["m1:m1", "call:c1", "result:c1"]
    assert _shape(thread.row) == [*before, "m2:m2", f"call:{_CALL}"]
    posted = [*result, _user("m2", "m2 edited")]
    assert await thread.send("r0", posted, "m2", looks=True, killed=True) == 200

    assert await thread.send("r1", [_user("m3", "m3")], "r0") == 200

    turn = ["m2:m2 edited", "call:c2", "result:c2", "assistant"]
    assert await _stored(thread) == [*before, *turn, "m3:m3", "assistant"]


async def test_the_answer_of_a_run_whose_prompt_a_branch_edited_drops_that_branch() -> None:
    options = _options("none", True)
    thread = _AskingThread(await _user_named("asker"), ask=_approval, **options)
    _, resume = _answer(_approval)

    thread.asks = True
    assert await thread.send("m1", [_user("m1", "m1")]) == 200
    assert await thread.send("r0", [_user("n", "n")], "m1", resume=resume) == 200
    edited = [_user("n", "n edited"), _user("y", "y")]
    assert await thread.send("r1", edited, "r0") == 200
    assert "y:y" in _shape(thread.row)

    assert await thread.send("r2", [_user("z", "z")], "r0") == 200

    assert await _stored(thread) == ["m1:m1", *_ANSWERED]


async def test_an_edit_in_a_killed_run_keeps_the_question_it_was_posted_after() -> None:
    options = _options("sliding-1", True)
    thread = _AskingThread(await _user_named("asker"), ask=_approval, **options)
    _, resume = _answer(_approval)
    before: list[str] = []

    for turn in (1, 2, 3):
        source = f"m{turn - 1}" if turn > 1 else None
        assert await thread.send(f"m{turn}", [_user(f"m{turn}", "m")], source, looks=True) == 200
        before += [f"m{turn}:m", f"call:c{turn}", f"result:c{turn}", "assistant"]
    thread.asks = True
    assert await thread.send("m4", [_user("m4", "m")], "m3") == 200
    before += ["m4:m", f"call:{_CALL}"]
    assert _shape(thread.row) == before
    assert await thread.send("r0", [_user("n", "n")], "m4", resume=resume, killed=True) == 200

    assert await thread.send("r1", [_user("n", "n edited")], "r0") == 200

    assert _shape(thread.row) == [*before, "n:n edited", "assistant"]
