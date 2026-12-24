from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models.stored_snapshot import StoredSnapshot
from pydantic_ai import FunctionToolset, RunContext, Tool
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai_harness.compaction import SummarizingCompaction

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.mark_waiting import mark_waiting
from django_ag_ui.agent.utils import WAITING_MARK
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import (
    _PICK,
    _assert_no_id_twice,
    _body,
    _frames,
    _row,
    _user,
    _user_named,
)

_COMPACTS = pytest.mark.parametrize("compacts", [False, True], ids=["uncompacted", "compacted"])
_PURGE = ("purge", {"target": "old"}, "c-purge")
_WIPE = ("purge", {"target": "logs"}, "c-wipe")
_BROWSER = ("pick", {}, "c-pick")
_PICKED = {"id": "picked-1", "role": "tool", "toolCallId": "c-pick", "content": "7"}


def _summarize(_messages: list[ModelMessage], _info: Any) -> ModelResponse:
    return ModelResponse(parts=[TextPart("SUMMARY")])


class _Purges:
    """A thread whose model looks, then makes ``calls``, some held for approval, then answers."""

    def __init__(
        self, user: Any, *calls: Any, compacts: bool = False, purge: Any = None, **options: Any
    ) -> None:
        self.fails: str | None = None
        self.store = _ThreadStore()
        self.ran: list[str] = []
        self.seen: list[list[ModelMessage]] = []
        self.script: list[Any] = [[("look", {}, "c-look")], list(calls)]
        strategy = SummarizingCompaction(model=FunctionModel(_summarize), keep_messages=2)
        tools = [
            Tool(self._look, name="look"),
            Tool(self._purge, name="purge", requires_approval=True, **(purge or {})),
        ]
        self.options = {
            "model": FunctionModel(stream_function=self._stream),
            "step_store": DefaultStepStore,
            "conversation_store": self.store,
            "get_user": lambda _request: user,
            "toolsets": [FunctionToolset(tools)],
            "capabilities": [strategy, CompactionThreshold(tokens=100)] if compacts else [],
            **options,
        }
        self.view = DjangoAGUIView(_registry(), **self.options)

    def _look(self) -> str:
        if self.fails == "look":
            raise PermissionDenied("no lookup")
        return "ok " * 200

    def _purge(self, target: str) -> str:
        self.ran.append(target)
        if self.fails == "purge":
            raise PermissionDenied("no purge")
        return f"purged {target}"

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        for index, (name, args, call_id) in enumerate(self.script.pop(0) if self.script else []):
            yield {
                index: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=call_id)
            }
        if len(self.seen) > 2:
            yield "done"

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self.store))

    async def answered(
        self, run_id: str, *messages: Any, answers: Any = (), source: Any = None, **options: Any
    ) -> Any:
        body = json.loads(_body(list(messages), run_id=run_id, **{"tools": [_PICK], **options}))
        request = _post(json.dumps({**body, "resume": list(answers)}).encode())
        return await self.view(request, **({"resume_from": source} if source else {}))

    async def post(self, run_id: str, *messages: Any, **options: Any) -> list[dict[str, Any]]:
        return _frames(await _drain(await self.answered(run_id, *messages, **options)))


def _asks(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """An assistant message asking for one call, in the shape a client posts it."""
    function = {"name": name, "arguments": json.dumps(args)}
    call = {"id": call_id, "type": "function", "function": function}
    return {"id": f"asks-{call_id}", "role": "assistant", "toolCalls": [call]}


def _answer(call_id: str, **payload: Any) -> dict[str, Any]:
    return {"interruptId": f"int-{call_id}", "status": "resolved", "payload": payload}


_APPROVED = _answer("c-purge", approved=True)


def _exchange(messages: list[ModelMessage]) -> list[tuple[str, str, Any]]:
    """The calls and results ``messages`` hold past the look, in the order the model reads them."""
    return [
        ("call", p.tool_call_id, p.args_as_dict())
        if isinstance(p, ToolCallPart)
        else ("result", p.tool_call_id, str(p.content))
        for message in messages
        for p in message.parts
        if isinstance(p, ToolCallPart | ToolReturnPart) and p.tool_call_id != "c-look"
    ]


async def _held(*calls: Any, **options: Any) -> _Purges:
    thread = _Purges(await _user_named("approver"), *calls, **options)
    await thread.post("first", _user("u1", "purge it"))
    assert _said(thread.row) == ["purge it", "call", "result", "call"]
    assert thread.ran == []
    return thread


@_COMPACTS
@pytest.mark.django_db(transaction=True)
async def test_a_resume_that_approves_a_call_runs_it_once_as_the_server_held_it(
    compacts: bool,
) -> None:
    thread = await _held(_PURGE, compacts=compacts)
    before = thread.row

    frames = await thread.post("second", answers=[_APPROVED], source="first")

    assert thread.ran == ["old"]
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _exchange(thread.seen[-1]) == [
        ("call", "c-purge", {"target": "old"}),
        ("result", "c-purge", "purged old"),
    ]
    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["result", "done"]
    _assert_no_id_twice(thread.row)


@_COMPACTS
@pytest.mark.parametrize(
    ("denial", "told"),
    [
        (_answer("c-purge", approved=False, reason="keep them"), "keep them"),
        ({"interruptId": "int-c-purge", "status": "cancelled"}, "Cancelled by user."),
    ],
    ids=["denied", "cancelled"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_resume_that_denies_a_call_does_not_run_it(
    denial: dict[str, Any], told: str, compacts: bool
) -> None:
    thread = await _held(_PURGE, compacts=compacts)
    before = thread.row

    frames = await thread.post("second", answers=[denial], source="first")

    assert thread.ran == []
    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _exchange(thread.seen[-1])[1:] == [("result", "c-purge", told)]
    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["result", "done"]


@pytest.mark.django_db(transaction=True)
async def test_only_a_run_that_ends_on_an_open_call_keeps_an_interrupted_snapshot() -> None:
    thread = await _held(_PURGE)
    await thread.post("second", answers=[_APPROVED], source="first")

    kept = StoredSnapshot.objects.filter(state="interrupted").values_list("run_id", flat=True)

    assert [run_id async for run_id in kept] == ["first"]


@pytest.mark.django_db(transaction=True)
async def test_an_approval_of_a_call_the_run_did_not_hold_runs_nothing() -> None:
    thread = await _held(_PURGE)
    unheld = _asks("c-unheld", "purge", {"target": "all"})
    await thread.post("second", *thread.row, unheld, _user("u2", "and now"))
    before = thread.row
    assert "c-unheld" in str(before)

    approval = _answer("c-unheld", approved=True)
    frames = await thread.post("third", answers=[approval], source="first")
    refused = await thread.answered("fourth", answers=[approval], source="second")

    assert (frames[-1]["type"], refused.status_code) == ("RUN_ERROR", 404)
    assert thread.ran == []


@pytest.mark.django_db(transaction=True)
async def test_an_approved_call_runs_with_the_arguments_the_run_held() -> None:
    thread = await _held(_PURGE)
    edited = _asks("c-purge", "purge", {"target": "all"})
    await thread.post("second", *thread.row[:-1], edited, _user("u2", "and now"))
    assert '{"target": "all"}' in str(thread.row)

    refused = await thread.answered("third", answers=[_APPROVED], source="second")
    assert (refused.status_code, thread.ran) == (404, [])

    await thread.post("fourth", edited, answers=[_APPROVED], source="first")
    assert thread.ran == ["old"]


@pytest.mark.parametrize(
    ("answer", "options"),
    [
        (_answer("c-purge", approved=True, editedArgs={"target": "all"}), {}),
        (_answer("c-other", approved=True), {}),
        (_APPROVED, {"thread_id": "t2"}),
    ],
    ids=["edited-arguments", "unknown-call", "another-thread"],
)
@pytest.mark.django_db(transaction=True)
async def test_an_approval_of_anything_but_the_held_call_runs_nothing(
    answer: dict[str, Any], options: dict[str, Any]
) -> None:
    thread = await _held(_PURGE)

    frames = await thread.post("second", answers=[answer], source="first", **options)

    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", [])


@pytest.mark.django_db(transaction=True)
async def test_another_owners_held_call_is_not_run() -> None:
    thread = await _held(_PURGE)
    other = await _user_named("someone-else")
    thread.view = DjangoAGUIView(
        _registry(), **{**thread.options, "get_user": lambda _request: other}
    )

    response = await thread.answered("second", answers=[_APPROVED], source="first")

    assert (response.status_code, thread.ran) == (404, [])


@pytest.mark.django_db(transaction=True)
async def test_a_call_the_browser_was_asked_for_is_not_approved_into_a_server_tool() -> None:
    thread = _Purges(await _user_named("approver"), _PURGE)
    server = thread.view
    look = Tool(thread._look, name="look")
    thread.view = DjangoAGUIView(
        _registry(), **{**thread.options, "toolsets": [FunctionToolset([look])]}
    )
    await thread.post("first", _user("u1", "go"), tools=[{**_PICK, "name": "purge"}])
    assert _said(thread.row)[-1] == "call"
    thread.view = server

    frames = await thread.post("second", answers=[_APPROVED], source="first")

    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", [])


@pytest.mark.django_db(transaction=True)
async def test_a_result_posted_for_a_held_call_does_not_reach_the_model() -> None:
    thread = await _held(_PURGE)

    result = {**_PICKED, "toolCallId": "c-purge", "content": "purged"}
    await thread.post("second", result, source="first")

    assert (_exchange(thread.seen[-1]), thread.ran) == ([], [])


@pytest.mark.django_db(transaction=True)
async def test_a_run_that_failed_on_its_approved_call_does_not_offer_it_again() -> None:
    thread = await _held(_PURGE)
    thread.fails = "purge"
    frames = await thread.post("second", answers=[_APPROVED], source="first")
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old"])
    thread.fails = None

    refused = await thread.answered("third", answers=[_APPROVED], source="second")

    assert (refused.status_code, thread.ran) == (404, ["old"])


@_COMPACTS
@pytest.mark.parametrize("store", [None, DefaultRunStore], ids=["no-run-store", "run-store"])
@pytest.mark.django_db(transaction=True)
async def test_answers_to_an_approval_and_a_browser_call_of_one_turn_both_reach_the_model(
    store: Any, compacts: bool
) -> None:
    thread = await _held(_PURGE, _BROWSER, compacts=compacts, run_store=store and store())
    before = thread.row

    await thread.post("second", _PICKED, answers=[_APPROVED], source="first")

    assert thread.ran == ["old"]
    assert _exchange(thread.seen[-1]) == [
        ("call", "c-purge", {"target": "old"}),
        ("call", "c-pick", {}),
        ("result", "c-purge", "purged old"),
        ("result", "c-pick", "7"),
    ]
    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["result", "result", "done"]


@pytest.mark.django_db(transaction=True)
async def test_a_browser_answer_alone_tells_the_model_the_held_call_was_not_made() -> None:
    thread = await _held(_PURGE, _BROWSER)

    await thread.post("second", _PICKED, source="first")

    assert thread.ran == []
    [held, picked] = _exchange(thread.seen[-1])[2:]
    assert held[:2] == ("result", "c-purge")
    assert "interrupted before a result" in held[2]
    assert picked == ("result", "c-pick", "7")


@pytest.mark.parametrize("beside", [_WIPE, _BROWSER], ids=["approval", "browser"])
@pytest.mark.django_db(transaction=True)
async def test_an_approval_that_leaves_a_call_open_runs_nothing_until_all_are_answered(
    beside: Any,
) -> None:
    thread = await _held(_PURGE, beside)

    frames = await thread.post("second", answers=[_APPROVED], source="first")
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", [])

    if beside is _WIPE:
        full: Any = {"answers": [_APPROVED, _answer("c-wipe", approved=False)]}
        await thread.post("third", source="first", **full)
    else:
        await thread.post("third", _PICKED, answers=[_APPROVED], source="first")
    assert thread.ran == ["old"]


@pytest.mark.parametrize("deferral", [{"kind": "question"}, {}], ids=["question", "plain"])
@pytest.mark.django_db(transaction=True)
async def test_an_answer_to_a_call_a_server_tool_deferred_reaches_the_model(
    deferral: dict[str, Any],
) -> None:
    def look() -> str:
        return "ok"

    def ask() -> str:
        raise CallDeferred(**deferral)

    thread = _Purges(
        await _user_named("approver"),
        ("ask", {}, "c-ask"),
        toolsets=[FunctionToolset([look, ask])],
    )
    await thread.post("first", _user("u1", "ask"))

    answer = {**_PICKED, "toolCallId": "c-ask", "content": "blue"}
    response = await thread.answered("second", answer, source="first")

    assert response.status_code == 200
    await _drain(response)
    assert _exchange(thread.seen[-1]) == [("call", "c-ask", {}), ("result", "c-ask", "blue")]


@pytest.mark.parametrize(
    ("store", "status", "runs"),
    [(None, 404, [False, True]), (DefaultRunStore, 200, [False, True, True])],
    ids=["no-run-store", "run-store"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_call_held_again_once_approved_needs_a_run_store_to_be_answered(
    store: Any, status: int, runs: list[bool]
) -> None:
    ran: list[bool] = []

    def look() -> str:
        return "ok"

    def confirm(ctx: RunContext[Any]) -> str:
        ran.append(ctx.tool_call_approved)
        raise ApprovalRequired

    thread = _Purges(
        await _user_named("approver"),
        ("confirm", {}, "c-confirm"),
        toolsets=[FunctionToolset([look, confirm])],
        run_store=store and store(),
    )
    await thread.post("first", _user("u1", "confirm"))
    approval = _answer("c-confirm", approved=True)
    await thread.post("second", answers=[approval], source="first")
    assert ran == [False, True]

    response = await thread.answered("third", answers=[approval], source="second")

    assert response.status_code == status
    if status == 200:
        await _drain(response)
    assert ran == runs


@pytest.mark.django_db(transaction=True)
async def test_a_result_posted_for_a_server_call_that_failed_does_not_reach_the_model() -> None:
    thread = _Purges(await _user_named("approver"))
    thread.fails = "look"
    frames = await thread.post("first", _user("u1", "look"))
    assert frames[-1]["type"] == "RUN_ERROR"

    result = {**_PICKED, "toolCallId": "c-look", "content": "found"}
    refused = await thread.answered("second", result, source="first")

    assert (refused.status_code, len(thread.seen)) == (404, 1)


@pytest.mark.django_db(transaction=True)
async def test_an_answer_to_a_browser_call_made_first_resumes_the_run() -> None:
    thread = _Purges(await _user_named("approver"))
    thread.script = [[_BROWSER]]
    await thread.post("first", _user("u1", "pick"))
    unanswered = await thread.answered("second", _user("u2", "and"), source="first")
    assert unanswered.status_code == 404

    await thread.post("third", _PICKED, source="first")

    assert _exchange(thread.seen[-1]) == [("call", "c-pick", {}), ("result", "c-pick", "7")]
    assert _said(thread.row)[:3] == ["pick", "call", "result"]


@pytest.mark.parametrize("store", [None, DefaultRunStore], ids=["no-run-store", "run-store"])
@pytest.mark.django_db(transaction=True)
async def test_an_answer_to_a_call_under_an_id_answered_before_reaches_the_model(
    store: Any,
) -> None:
    thread = await _held(_BROWSER, run_store=store and store())
    await thread.post("second", _PICKED, source="first")
    thread.script = [[_BROWSER]]
    await thread.post("third", _user("u3", "again"), source="second")
    again = {**_PICKED, "id": "picked-2", "content": "8"}

    response = await thread.answered("fourth", again, source="third")

    assert response.status_code == 200
    await _drain(response)
    assert _exchange(thread.seen[-1]) == [
        ("call", "c-pick", {}),
        ("result", "c-pick", "7"),
        ("call", "c-pick", {}),
        ("result", "c-pick", "8"),
    ]
    assert [m["content"] for m in thread.row if m.get("toolCallId") == "c-pick"] == ["7", "8"]


@pytest.mark.django_db(transaction=True)
async def test_a_parked_call_under_an_id_answered_before_stores_its_answer() -> None:
    def look() -> str:
        return "ok"

    def ask() -> str:
        raise CallDeferred

    thread = _Purges(
        await _user_named("approver"),
        ("ask", {}, "c-ask"),
        toolsets=[FunctionToolset([look, ask])],
        run_store=DefaultRunStore(),
    )
    answer = {**_PICKED, "toolCallId": "c-ask", "content": "blue"}
    await thread.post("first", _user("u1", "ask"))
    await thread.post("second", answer, source="first")
    thread.script = [[("ask", {}, "c-ask")]]
    await thread.post("third", _user("u3", "again"), source="second")

    again = {**answer, "id": "picked-2", "content": "green"}
    await thread.post("fourth", again, source="third")

    assert _exchange(thread.seen[-1])[-1] == ("result", "c-ask", "green")
    assert [m["content"] for m in thread.row if m.get("toolCallId") == "c-ask"] == ["blue", "green"]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_that_answers_a_browser_call_gives_the_model_the_call() -> None:
    thread = await _held(_BROWSER)
    before = thread.row

    await thread.post("second", _PICKED, source="first", thread_id="t2")

    assert _exchange(thread.seen[-1]) == [("call", "c-pick", {}), ("result", "c-pick", "7")]
    assert thread.row == before
    assert _said(thread.store.rows["t2"].messages) == [*_said(before), "result", "done"]


@pytest.mark.parametrize("told", ["nothing", "already-replied-to", "another-call"])
@pytest.mark.django_db(transaction=True)
async def test_a_resume_that_does_not_answer_the_open_call_runs_without_it(told: str) -> None:
    thread = await _held(_BROWSER)
    replied = {"id": "a9", "role": "assistant", "content": "a lucky one"}
    posted = {
        "nothing": [],
        "already-replied-to": [*thread.row, _PICKED, replied],
        "another-call": [{**_PICKED, "toolCallId": "c-unknown"}],
    }[told]

    frames = await thread.post("second", *posted, _user("u2", "and now"), source="first")

    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _exchange(thread.seen[-1]) == []


class _CountingStore(DefaultStepStore):
    """A step store that notes each snapshot read, and whether it asked for an interrupted one."""

    reads: ClassVar[list[bool]] = []

    async def latest_snapshot(self, *, run_id: str, include_interrupted: bool = False) -> Any:
        self.reads.append(include_interrupted)
        return await super().latest_snapshot(run_id=run_id, include_interrupted=include_interrupted)


@pytest.mark.parametrize("parked", [False, True], ids=["no-answer", "parked"])
@pytest.mark.django_db(transaction=True)
async def test_a_resume_with_nothing_to_look_up_reads_one_snapshot(parked: bool) -> None:
    run_store = DefaultRunStore() if parked else None
    thread = await _held(_PURGE, step_store=_CountingStore, run_store=run_store)
    _CountingStore.reads.clear()

    if parked:
        await thread.post("second", answers=[_APPROVED], source="first")
    else:
        await thread.post("second", _user("u2", "and now"), source="first")

    assert _CountingStore.reads == [parked]


@pytest.mark.django_db(transaction=True)
async def test_a_run_store_lets_an_approval_edit_the_arguments() -> None:
    thread = await _held(_PURGE, run_store=DefaultRunStore())
    edited = _answer("c-purge", approved=True, editedArgs={"target": "older"})

    await thread.post("second", answers=[edited], source="first")

    assert thread.ran == ["older"]


@pytest.mark.parametrize("anonymous", [False, True], ids=["no-run-store", "anonymous"])
@pytest.mark.django_db(transaction=True)
async def test_an_approval_no_run_store_owns_runs_the_call_again_when_posted_again(
    anonymous: bool,
) -> None:
    options: dict[str, Any] = {}
    if anonymous:
        keeper = SimpleNamespace(user=await _user_named("keeper"))
        options = {
            "run_store": DefaultRunStore(),
            "get_user": lambda _request: AnonymousUser(),
            "require_authenticated": False,
            # The default step store serves no anonymous caller, so this one reads as ``keeper``.
            "step_store": lambda _request: DefaultStepStore(keeper),
        }
    thread = await _held(_PURGE, **options)

    await thread.post("second", answers=[_APPROVED], source="first")
    await thread.post("third", answers=[_APPROVED], source="first")

    assert thread.ran == ["old", "old"]


def test_the_waiting_mark_keeps_the_metadata_of_the_response_it_is_put_on() -> None:
    response = ModelResponse(parts=[TextPart("hi")], metadata={"kept": 1})

    [marked] = mark_waiting([response], [])

    assert marked.metadata == {"kept": 1, WAITING_MARK: {}}
    assert response.metadata == {"kept": 1}


@pytest.mark.django_db(transaction=True)
async def test_with_a_run_store_an_approval_counts_once_and_a_browser_answer_still_resumes() -> (
    None
):
    thread = await _held(_PURGE, run_store=DefaultRunStore())
    await thread.post("second", answers=[_APPROVED], source="first")
    frames = await thread.post("third", answers=[_APPROVED], source="first")
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old"])
    thread.script = [[_BROWSER]]
    await thread.post("fourth", *thread.row, _user("u4", "pick"))

    await thread.post("fifth", _PICKED, source="fourth")

    told = [entry for entry in _exchange(thread.seen[-1]) if entry[1] == "c-pick"]
    assert told == [("call", "c-pick", {}), ("result", "c-pick", "7")]


@pytest.mark.django_db(transaction=True)
async def test_a_private_result_and_the_waiting_mark_reach_neither_stream_nor_thread() -> None:
    thread = _Purges(await _user_named("approver"), _PURGE, purge={"ui_visibility": "private"})
    await thread.post("first", _user("u1", "purge it"))

    frames = await thread.post("second", answers=[_APPROVED], source="first")

    assert thread.ran == ["old"]
    assert _exchange(thread.seen[-1])[-1] == ("result", "c-purge", "purged old")
    for shown in (str(frames), str(thread.row)):
        assert "purged old" not in shown
        assert WAITING_MARK not in shown
