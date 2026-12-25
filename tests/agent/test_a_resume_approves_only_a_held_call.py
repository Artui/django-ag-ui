from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest
from django.http import StreamingHttpResponse
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import FunctionToolset, RunContext, Tool
from pydantic_ai.exceptions import ApprovalRequired, CallDeferred
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui import ToolRegistry
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import RUN_LEASE
from tests.agent.test_a_resume_that_answers_an_open_call import _answer, _asks, _exchange
from tests.agent.test_park_run import _interleaved, _settled
from tests.agent.test_queued_browser_start import _drain, _post, _route
from tests.agent.test_resumed_history_through_the_view import _user
from tests.agent.worker_queue import WorkerQueue

pytestmark = pytest.mark.django_db(transaction=True)

_each_start = pytest.mark.parametrize("queued", [False, True], ids=["connected", "queued"])

_ASK = ("ask", {}, "c-ask")
_SURVEY = ("survey", {}, "c-survey")
_CONFIRM = ("confirm", {}, "c-confirm")
_PURGE = ("purge", {"target": "old"}, "c-purge")


class _Parks:
    """A thread whose first run makes ``calls`` and parks; ``ran`` lists each tool that ran."""

    def __init__(self, *calls: Any) -> None:
        self.ran: list[str] = []
        self.seen: list[list[ModelMessage]] = []
        self.calls = list(calls)
        tools = [
            Tool(self._ask, name="ask"),
            Tool(self._survey, name="survey", requires_approval=True),
            Tool(self._confirm, name="confirm", requires_approval=True),
            Tool(self._purge, name="purge", requires_approval=True),
        ]
        self.server = AGUIServer(
            ToolRegistry(),
            id="helper",
            model=FunctionModel(stream_function=self._stream),
            csrf_exempt=True,
            conversation_store=DefaultConversationStore(),
            step_store=DefaultStepStore,
            run_store=DefaultRunStore(),
            toolsets=[FunctionToolset(tools)],
            config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=120),
            firing_queue=self,
        )
        self.queue = WorkerQueue(AGUIHeadlessRunner(self.server))

    def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
        return self.queue.enqueue(spec_name, params, actor=actor)

    def _ask(self) -> str:
        raise CallDeferred(kind="question")

    def _survey(self) -> str:
        self.ran.append("survey")
        raise CallDeferred(kind="question")

    def _confirm(self, ctx: RunContext[Any]) -> str:
        self.ran.append("confirm")
        if self.ran.count("confirm") == 1:
            raise ApprovalRequired
        return "confirmed"

    def _purge(self, target: str) -> str:
        self.ran.append(target)
        return f"purged {target}"

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        calls, self.calls = self.calls, []
        for index, (name, args, call_id) in enumerate(calls):
            yield {
                index: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=call_id)
            }
        if not calls:
            yield "done"

    async def post(
        self,
        run_id: str,
        *messages: Any,
        source: str | None = None,
        answers: Any = (),
        queued: bool = False,
    ) -> Any:
        """Post one request and run what it starts to its end; the refusal, if it is refused."""
        body = {
            "threadId": "t1",
            "runId": run_id,
            "messages": list(messages),
            "tools": [],
            "context": [],
            "state": None,
            "forwardedProps": {"detach": queued},
            "resume": list(answers),
        }
        request = _post(json.dumps(body).encode())
        route = _route(self.server, "resume" if source else "endpoint")
        response = await route(request, **({"resume_from": source} if source else {}))
        if response.status_code != 200:
            return response
        if queued:
            await self.queue.work()
        else:
            assert isinstance(response, StreamingHttpResponse)
            await _drain(response)
        await _settled("t1", request)
        return None

    async def parked(self) -> tuple[Any, ...]:
        state = await DefaultRunStore().get("t1", request=_post(b"{}"))
        assert state is not None
        waiting = {call.tool_call_id: call.kind for call in state.waiting}
        return state.status, state.last_run_id, state.active_run_id, waiting


def _result(call_id: str, content: str) -> dict[str, Any]:
    return {"id": f"r-{call_id}", "role": "tool", "toolCallId": call_id, "content": content}


async def _refused(
    thread: _Parks, source: str, *approve: str, unheld: list[str], queued: bool
) -> None:
    """Approve ``approve``, which has to run nothing, queue nothing and leave the park as it was."""
    parked, ran, asked = await thread.parked(), list(thread.ran), len(thread.seen)
    enqueued = len(thread.queue.enqueued)
    answers = [_answer(call, approved=True) for call in approve]

    response = await thread.post("refused", source=source, answers=answers, queued=queued)

    assert (thread.ran, await thread.parked()) == (ran, parked)
    assert response is not None and response.status_code == 404
    assert json.loads(response.content) == {
        "error": "no call is held for that approval",
        "calls": unheld,
        "thread_id": "t1",
    }
    assert (len(thread.seen), len(thread.queue.enqueued)) == (asked, enqueued)


@_each_start
async def test_an_approved_call_that_waits_for_a_result_is_not_approved_again(
    queued: bool,
) -> None:
    thread = _Parks(_SURVEY)
    await thread.post("first", _user("u1", "go"))
    approval = _answer("c-survey", approved=True)
    await thread.post("second", source="first", answers=[approval], queued=queued)
    assert thread.ran == ["survey"]
    parked = (ThreadRunStatus.WAITING, "second", None, {"c-survey": "question"})
    assert await thread.parked() == parked

    await _refused(thread, "second", "c-survey", unheld=["c-survey"], queued=queued)

    result = _result("c-survey", "blue")
    assert await thread.post("third", result, source="second", queued=queued) is None
    assert _exchange(thread.seen[-1]) == [
        ("call", "c-survey", {}),
        ("result", "c-survey", "blue"),
    ]
    assert thread.ran == ["survey"]
    assert await thread.parked() == (ThreadRunStatus.IDLE, "third", None, {})


@_each_start
async def test_an_approval_of_a_call_that_ran_leaves_the_held_one_beside_it_open(
    queued: bool,
) -> None:
    thread = _Parks(_CONFIRM, _PURGE)
    await thread.post("first", _user("u1", "go"))
    both = [_answer("c-confirm", approved=True), _answer("c-purge", approved=True)]
    await thread.post("second", source="first", answers=both, queued=queued)
    assert sorted(thread.ran) == ["confirm", "old"]
    parked = (ThreadRunStatus.WAITING, "second", None, {"c-confirm": "approval"})
    assert await thread.parked() == parked

    await _refused(thread, "second", "c-confirm", "c-purge", unheld=["c-purge"], queued=queued)

    assert await thread.post("third", source="second", answers=both[:1], queued=queued) is None
    assert sorted(thread.ran) == ["confirm", "confirm", "old"]
    results = {entry[1:] for entry in _exchange(thread.seen[-1]) if entry[0] == "result"}
    assert results == {("c-confirm", "confirmed"), ("c-purge", "purged old")}
    assert await thread.parked() == (ThreadRunStatus.IDLE, "third", None, {})


@_each_start
async def test_an_approval_of_a_question_beside_a_held_call_runs_neither(queued: bool) -> None:
    thread = _Parks(_PURGE, _ASK)
    await thread.post("first", _user("u1", "go"))

    await _refused(thread, "first", "c-purge", "c-ask", unheld=["c-ask"], queued=queued)

    assert thread.ran == []


@pytest.mark.parametrize(
    ("answer", "ran", "told"),
    [
        (_answer("c-purge", approved=True), ["old"], "purged old"),
        (_answer("c-purge", approved=True, editedArgs={"target": "new"}), ["new"], "purged new"),
        (_answer("c-purge", approved=False, reason="keep them"), [], "keep them"),
        ({"interruptId": "int-c-purge", "status": "cancelled"}, [], "Cancelled by user."),
    ],
    ids=["approved", "edited", "denied", "cancelled"],
)
@_each_start
async def test_a_held_call_and_a_question_are_answered_by_one_resume(
    answer: dict[str, Any], ran: list[str], told: str, queued: bool
) -> None:
    thread = _Parks(_PURGE, _ASK)
    await thread.post("first", _user("u1", "go"))

    result = _result("c-ask", "blue")
    refused = await thread.post("second", result, source="first", answers=[answer], queued=queued)

    assert (refused, thread.ran) == (None, ran)
    results = {entry[1:] for entry in _exchange(thread.seen[-1]) if entry[0] == "result"}
    assert results == {("c-purge", told), ("c-ask", "blue")}
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})


@_each_start
async def test_one_resume_approves_a_held_call_and_denies_another(queued: bool) -> None:
    thread = _Parks(_CONFIRM, _PURGE)
    await thread.post("first", _user("u1", "go"))

    answers = [_answer("c-confirm", approved=False), _answer("c-purge", approved=True)]
    refused = await thread.post("second", source="first", answers=answers, queued=queued)

    assert (refused, thread.ran) == (None, ["old"])
    assert await thread.parked() == (ThreadRunStatus.IDLE, "second", None, {})


@_each_start
async def test_a_resume_runs_the_call_as_held_whatever_call_it_posts(queued: bool) -> None:
    thread = _Parks(_PURGE)
    await thread.post("first", _user("u1", "go"))

    posted = _asks("c-purge", "purge", {"target": "all"})
    approval = _answer("c-purge", approved=True)
    refused = await thread.post("second", posted, source="first", answers=[approval], queued=queued)

    assert (refused, thread.ran) == (None, ["old"])


async def test_an_approval_another_run_overtook_names_that_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread = _Parks(_PURGE)
    await thread.post("first", _user("u1", "go"))
    left_open = DjangoAGUIView._left_open

    async def overtaken(self: DjangoAGUIView, request: Any, run_input: Any, **kwargs: Any) -> Any:
        found = await left_open(self, request, run_input, **kwargs)
        claim = await DefaultRunStore().claim("t1", "rival", request=request, lease=RUN_LEASE)
        assert claim.claimed
        return found

    monkeypatch.setattr(DjangoAGUIView, "_left_open", overtaken)
    response = await thread.post(
        "second", source="first", answers=[_answer("c-purge", approved=True)]
    )

    assert (response.status_code, json.loads(response.content)["run_id"]) == (409, "rival")
    assert thread.ran == []


@pytest.mark.parametrize(
    ("messages", "answers"),
    [([], [_answer("c-purge", approved=False)]), ([_result("c-ask", "blue")], [])],
    ids=["denial", "result"],
)
@_each_start
async def test_an_answer_that_approves_nothing_still_takes_its_park_once(
    monkeypatch: pytest.MonkeyPatch, messages: list[Any], answers: list[Any], queued: bool
) -> None:
    thread = _Parks(_PURGE if answers else _ASK)
    await thread.post("first", _user("u1", "go"))
    answer: dict[str, Any] = {"source": "first", "answers": answers, "queued": queued}

    async def inner(_store: Any, _thread_id: str, _request: Any) -> None:
        assert await thread.post("inner", *messages, **answer) is None

    _interleaved(monkeypatch, "outer", inner)
    response = await thread.post("outer", *messages, **answer)

    assert response is not None and response.status_code == 404
    assert json.loads(response.content) == {"error": "no resumable run", "run_id": "first"}
    assert len(thread.seen) == 2
