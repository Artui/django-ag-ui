from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import FunctionToolset, Tool, ToolReturn
from pydantic_ai.messages import (
    ModelMessage,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.threads_view import ThreadsView
from tests.agent.test_agui_view import _drain
from tests.agent.test_kept_user_messages_are_stored_once import _PICK
from tests.agent.test_replay_head import _Client
from tests.agent.test_resumed_history_through_the_view import _frames, _user
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user
from tests.stored_messages import load_messages, load_row, save_messages

pytestmark = pytest.mark.django_db(transaction=True)

_STOPPED = {"run_id": "r1", "reason": "round-limit", "limit": 10}
_RESULT = {"id": "picked-1", "role": "tool", "toolCallId": "c1", "content": "blue"}
_STORES = pytest.mark.parametrize(
    "stores",
    [
        {},
        {"step_store": DefaultStepStore},
        {"step_store": DefaultStepStore, "run_store": DefaultRunStore()},
    ],
    ids=["thread", "steps", "runs"],
)


class _Chat:
    """A mount whose agent asks the page to pick until it is told to answer."""

    def __init__(self, **stores: Any) -> None:
        self.seen: list[list[ModelMessage]] = []
        self.picks: Sequence[str] = ()
        self.looks = False
        self.look: Any = "seen"
        self.fails = False
        self.server = AGUIServer(
            ToolRegistry(),
            model=FunctionModel(stream_function=self._stream),
            csrf_exempt=True,
            conversation_store=DefaultConversationStore(),
            toolsets=[
                FunctionToolset(
                    [
                        Tool(lambda: "gone", name="purge", requires_approval=True),
                        Tool(lambda: self.look, name="look"),
                    ]
                )
            ],
            config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
            **stores,
        )

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self.fails:
            raise RuntimeError("the provider failed")
        if self.looks:
            self.looks = False
            yield {0: DeltaToolCall(name="look", json_args="{}", tool_call_id="looked")}
            return
        if not self.picks:
            yield "done"
            return
        calls, self.picks = self.picks, ()
        for at, call in enumerate(calls):
            name = {"held": "purge", "seen": "look"}.get(call, "pick")
            yield {at: DeltaToolCall(name=name, json_args="{}", tool_call_id=call)}

    def _route(self, name: str) -> Any:
        patterns, _, _ = self.server.urls
        return next(p for p in patterns if p.name == name).callback

    async def post(
        self, run_id: str, messages: list[Any], *, source: str = "", detach: bool = False
    ) -> Any:
        body = {
            "threadId": "t1",
            "runId": run_id,
            "state": {},
            "messages": messages,
            "tools": [_PICK],
            "context": [],
            "forwardedProps": {"detach": True} if detach else {},
        }
        request = AuthedAsyncRequestFactory().post(
            "/", data=json.dumps(body), content_type="application/json"
        )
        given = {"resume_from": source} if source else {}
        response = await self._route("resume" if source else "endpoint")(request, **given)
        assert response.status_code == 200, response.content
        return response

    async def run(self, run_id: str, messages: list[Any], **options: Any) -> None:
        frames = _frames(await _drain(await self.post(run_id, messages, **options)))
        assert any(frame["type"] == "RUN_ERROR" for frame in frames) is self.fails

    async def met_the_limit(self, *calls: str, **options: Any) -> None:
        self.picks = calls or ("c1",)
        await self.run("r1", [_user("u1", "pick one")], **options)

    async def thread(self, method: str = "get", body: Any = None, user: int = 1) -> Any:
        request = getattr(AuthedAsyncRequestFactory(), method)(
            "/", **({} if body is None else {"data": json.dumps(body)})
        )
        request.user = authenticated_user(user)
        response = await self._route("thread")(request, thread_id="t1")
        return response.status_code, json.loads(response.content)

    async def stop(self, *results: Any, user: int = 1, **stopped: Any) -> Any:
        body = {"stopped": {**_STOPPED, **stopped}, "results": [*results]}
        return await self.thread("patch", body, user)

    async def replayed(self) -> list[dict[str, Any]]:
        request = AuthedAsyncRequestFactory().get("/", headers={"Accept": "text/event-stream"})
        response = await self._route("thread_events")(request, thread_id="t1")
        started, snapshot, *events = _frames(await _drain(response))
        client = _Client(snapshot["messages"])
        for event in events:
            client.add(event)
        results = [e["toolCallId"] for e in events if e["type"] == "TOOL_CALL_RESULT"]
        assert len(results) == len({*results})
        assert (started["type"], events[-1]["type"]) == ("RUN_STARTED", "RUN_FINISHED")
        return client.messages


def _read(messages: list[ModelMessage]) -> list[tuple[str, str]]:
    """What the model was sent, as the kind of each part and what it says."""
    kinds = {UserPromptPart: "prompt", ToolCallPart: "call", ToolReturnPart: "result"}
    parts = [part for message in messages for part in message.parts if type(part) in kinds]
    return [
        (kinds[type(p)], p.tool_call_id if isinstance(p, ToolCallPart) else str(p.content))
        for p in parts
    ]


_READ = [("prompt", "pick one"), ("call", "c1"), ("result", "blue")]


@_STORES
async def test_the_last_results_and_the_reason_are_stored_without_a_run(stores: Any) -> None:
    chat = _Chat(**stores)
    await chat.met_the_limit()
    _, before = await chat.thread()
    assert "stopped" not in before

    assert await chat.stop(_RESULT) == (200, {"thread_id": "t1", "stopped": _STOPPED})

    assert len(chat.seen) == 1
    status, after = await chat.thread()
    assert (status, after) == (
        200,
        {**before, "messages": [*before["messages"], _RESULT], "stopped": _STOPPED},
    )


@_STORES
@pytest.mark.parametrize("prompt", [True, False], ids=["prompt", "continue"])
async def test_the_next_run_of_another_page_reads_the_results(stores: Any, prompt: bool) -> None:
    chat = _Chat(**stores)
    await chat.met_the_limit()
    await chat.stop(_RESULT)
    _, thread = await chat.thread()

    said = [_user("u2", "go on")] if prompt else []
    await chat.run("r2", [*thread["messages"], *said])

    assert _read(chat.seen[-1]) == [*_READ, *([("prompt", "go on")] if prompt else [])]
    _, after = await chat.thread()
    assert "stopped" not in after
    assert after["messages"][:-1] == [*thread["messages"], *said]


@pytest.mark.parametrize("detach", [False, True], ids=["connected", "detached"])
@pytest.mark.parametrize("stores", [{}, {"run_store": DefaultRunStore()}], ids=["steps", "runs"])
@pytest.mark.parametrize("whole", [True, False], ids=["whole", "alone"])
async def test_a_resume_reads_the_stored_results(stores: Any, detach: bool, whole: bool) -> None:
    chat = _Chat(step_store=DefaultStepStore, **stores)
    await chat.met_the_limit(detach=detach)
    _, open_thread = await chat.thread()
    await chat.stop(_RESULT)

    said = _user("u2", "go on")
    # A page that loaded the thread before the results were stored posts the call without one.
    await chat.run("r2", [*(open_thread["messages"] if whole else []), said], source="r1")

    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]
    stored = await load_messages("t1")
    assert stored[:-1] == [*open_thread["messages"], _RESULT, said]
    _, after = await chat.thread()
    assert "stopped" not in after


async def _met_the_limit_after_a_step() -> _Chat:
    """A chat whose run ``r1`` has a settled step, which a resume that answers no call reads."""
    chat = _Chat(step_store=DefaultStepStore)
    chat.looks = True
    await chat.met_the_limit()
    return chat


@pytest.mark.parametrize("text", ["pick one", "pick two"], ids=["again", "edited"])
@pytest.mark.parametrize("asked", ["u0", "u1"])
@pytest.mark.parametrize("looks", [True, False], ids=["after-a-step", "at-once"])
async def test_a_prompt_asked_again_on_a_resume_takes_the_results_with_it(
    looks: bool, asked: str, text: str
) -> None:
    chat = _Chat(step_store=DefaultStepStore)
    await chat.run("r0", [_user("u0", "hello")])
    chat.looks, chat.picks = looks, ("c1",)
    await chat.run("r1", [_user("u1", "pick one")], source="r0")
    await chat.stop(_RESULT)

    await chat.run("r2", [_user(asked, text)], source="r1")

    ahead = [] if asked == "u0" else ["hello", "done"]
    said = [str(p.content) for m in chat.seen[-1] for p in m.parts if hasattr(p, "content")]
    assert said == [*ahead, text]
    stored = [m.get("content") for m in await load_messages("t1")]
    assert stored == [*ahead, text, "done"]


async def test_a_result_the_resume_posts_itself_is_the_one_it_reads() -> None:
    chat = _Chat(step_store=DefaultStepStore)
    await chat.met_the_limit()
    await chat.stop(_RESULT)

    await chat.run("r2", [{**_RESULT, "content": "red"}], source="r1")

    assert _read(chat.seen[-1]) == [*_READ[:-1], ("result", "red")]


@pytest.mark.parametrize("calls", [(), ("seen", "c1")], ids=["alone", "beside-a-server-call"])
async def test_a_replay_of_the_run_ends_with_the_stored_results(calls: Any) -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit(*calls)
    await chat.stop(_RESULT)

    replayed = await chat.replayed()

    assert len([m for m in replayed if m["role"] == "tool"]) == max(len(calls), 1)
    _, thread = await chat.thread()
    assert [(m["id"], m["role"]) for m in replayed] == [
        (m["id"], m["role"]) for m in thread["messages"]
    ]


async def test_a_run_that_fails_clears_the_reason() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    await chat.stop(_RESULT)
    _, thread = await chat.thread()
    chat.fails = True

    await chat.run("r2", thread["messages"])

    _, after = await chat.thread()
    assert "stopped" not in after
    assert _RESULT in after["messages"]


async def test_a_second_post_changes_nothing() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    first = await chat.stop(_RESULT)
    row = await StoredConversation.objects.values().aget(thread_id="t1")

    assert await chat.stop({**_RESULT, "id": "another"}) == first

    assert await StoredConversation.objects.values().aget(thread_id="t1") == row


async def test_results_can_come_in_two_posts() -> None:
    chat = _Chat()
    await chat.met_the_limit("c1", "c2")
    second = {**_RESULT, "id": "picked-2", "toolCallId": "c2", "content": "red"}

    await chat.stop(_RESULT)
    status, _ = await chat.stop(_RESULT, second)

    _, thread = await chat.thread()
    assert (status, thread["messages"][-2:]) == (200, [_RESULT, second])


async def test_a_reason_can_come_without_results_or_a_limit() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    stopped = {"run_id": "r1", "reason": "round-limit"}

    status, _ = await chat.thread("patch", {"stopped": stopped})

    _, thread = await chat.thread()
    assert (status, thread["stopped"], len(thread["messages"])) == (200, stopped, 2)


@pytest.mark.parametrize("taken", ["u1", ""])
async def test_a_result_under_a_taken_id_is_given_one(taken: str) -> None:
    chat = _Chat()
    await chat.met_the_limit()

    await chat.stop({**_RESULT, "id": taken})

    _, thread = await chat.thread()
    ids = [message["id"] for message in thread["messages"]]
    assert len({*ids, ""}) == 4
    assert thread["messages"][-1]["content"] == "blue"


async def test_a_result_keeps_its_error_and_none_of_the_servers_marks() -> None:
    chat = _Chat()
    await chat.met_the_limit()

    await chat.stop({**_RESULT, "error": "no colour", "metadata": {"answered_by": "me"}})

    assert (await load_messages("t1"))[-1] == {**_RESULT, "error": "no colour"}


@pytest.mark.parametrize(
    "results", [[{**_RESULT, "toolCallId": "c9"}], [_RESULT, _RESULT | {"toolCallId": "c9"}]]
)
async def test_a_result_for_a_call_the_run_did_not_leave_open_is_refused(results: Any) -> None:
    chat = _Chat()
    await chat.met_the_limit()
    row = await load_row("t1")

    status, body = await chat.stop(*results)

    assert (status, body["calls"]) == (400, ["c9"])
    assert await load_row("t1") == row


async def test_an_answered_call_takes_no_other_result() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    await chat.stop(_RESULT)

    status, body = await chat.stop({**_RESULT, "content": "red"})

    assert (status, body["calls"]) == (400, ["c1"])


async def test_another_person_finds_no_thread() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    row = await load_row("t1")

    assert await chat.stop(_RESULT, user=2) == (404, {"error": "not found"})

    assert await load_row("t1") == row


async def _refused(chat: _Chat, error: str, *results: Any, **stopped: Any) -> None:
    row = await load_row("t1")
    body = {"error": error, "thread_id": "t1"}
    assert await chat.stop(*results, **stopped) == (409, body)
    assert await load_row("t1") == row
    assert "stopped" not in (await chat.thread())[1]


_NOT_ITS_END = "the thread does not end on that run"


async def test_a_run_that_answered_met_no_limit() -> None:
    chat = _Chat()
    await chat.run("r1", [_user("u1", "hello")])

    await _refused(chat, "that run left no call open")


@_STORES
async def test_a_run_before_the_last_is_refused(stores: Any) -> None:
    chat = _Chat(**stores)
    await chat.met_the_limit()
    _, thread = await chat.thread()
    chat.picks = ("c2",)
    await chat.run("r2", [*thread["messages"], _RESULT])

    await _refused(chat, _NOT_ITS_END, {**_RESULT, "toolCallId": "c2"})


async def test_a_thread_whose_host_took_the_record_out_is_refused() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    await save_messages("t1", await load_messages("t1"))

    await _refused(chat, _NOT_ITS_END, _RESULT)


async def test_a_thread_whose_host_added_to_its_end_is_refused() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    await save_messages("t1", [*await load_row("t1"), _user("h1", "from the host")])

    await _refused(chat, _NOT_ITS_END, _RESULT)


async def test_a_host_that_takes_the_result_out_takes_the_reason_away() -> None:
    chat = await _met_the_limit_after_a_step()
    await chat.stop(_RESULT)
    await save_messages("t1", (await load_row("t1"))[:-1])

    _, thread = await chat.thread()
    assert "stopped" not in thread
    await chat.run("r2", [_user("u2", "go on")], source="r1")
    assert ("result", "blue") not in _read(chat.seen[-1])


async def _claimed(chat: _Chat, run_id: str) -> Any:
    request = AuthedAsyncRequestFactory().get("/")
    lease = timedelta(minutes=5)
    await DefaultRunStore().claim("t1", run_id, request=request, lease=lease)
    return request


async def test_a_run_that_begins_meanwhile_is_left_alone() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    await _claimed(chat, "r2")

    await _refused(chat, _NOT_ITS_END, _RESULT)


async def test_the_reason_is_not_told_while_another_run_has_the_thread() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    await chat.stop(_RESULT)
    request = await _claimed(chat, "r2")

    assert "stopped" not in (await chat.thread())[1]
    await DefaultRunStore().finish("t1", "r2", RunOutcome.ERROR, request=request)
    assert "stopped" not in (await chat.thread())[1]


@pytest.mark.parametrize("outcome", [RunOutcome.TIMED_OUT, RunOutcome.ERROR])
async def test_a_run_that_timed_out_or_failed_met_no_limit(outcome: Any) -> None:
    chat = _Chat()
    await chat.met_the_limit()
    chat = _Chat(run_store=DefaultRunStore())
    request = await _claimed(chat, "r1")
    await DefaultRunStore().finish("t1", "r1", outcome, request=request)

    await _refused(chat, _NOT_ITS_END, _RESULT)


async def test_a_run_whose_end_the_run_store_does_not_have_yet_is_taken() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    chat = _Chat(run_store=DefaultRunStore())
    await _claimed(chat, "r1")

    assert (await chat.stop(_RESULT))[0] == 200


async def test_a_run_that_has_only_stored_its_start_still_goes_on() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    row = await load_row("t1")
    record = next(m for m in row if m.get("activityType") == SAVED_RUN_ACTIVITY_TYPE)
    record["content"]["began"] = True
    await save_messages("t1", row)

    await _refused(chat, _NOT_ITS_END, _RESULT)


@_STORES
@pytest.mark.parametrize("calls", [("held",), ("c1", "held")], ids=["alone", "beside-a-pick"])
async def test_a_run_that_waits_on_an_approval_is_refused(stores: Any, calls: Any) -> None:
    chat = _Chat(**stores)
    await chat.met_the_limit(*calls)

    waits = "that run waits on a person"
    await _refused(chat, waits, {**_RESULT, "toolCallId": calls[0]})


@pytest.mark.parametrize("kind", ["approval", "question"])
async def test_a_call_that_only_the_run_store_says_a_person_answers_is_refused(kind: Any) -> None:
    chat = _Chat()
    await chat.met_the_limit()
    chat = _Chat(run_store=DefaultRunStore())
    request = await _claimed(chat, "r1")
    held = RunWaiting(kind=kind, summary="?", tool_call_id="c1", destructive=False)
    waits = {"waiting": (held,)}
    await DefaultRunStore().finish("t1", "r1", RunOutcome.WAITING, request=request, **waits)

    await _refused(chat, "that run waits on a person", _RESULT)


async def test_a_page_that_never_loaded_the_results_leaves_one_for_each_call() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    _, before = await chat.thread()
    await chat.stop(_RESULT)
    unfinished = {**_RESULT, "id": "own-1", "content": "Not finished"}

    await chat.run("r2", [*before["messages"], unfinished, _user("u2", "go on")])

    told = [m["content"] for m in await load_messages("t1") if m["role"] == "tool"]
    assert told == ["Not finished"]


async def test_a_visitor_is_told_the_reason_though_the_run_store_keeps_no_run_of_theirs() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    await chat.stop(_RESULT)
    stored = Conversation("t1", await load_row("t1"))

    class _Visitors(NullConversationStore):
        async def load(self, thread_id: str, *, request: Any) -> Any:
            return stored

    view = ThreadsView(
        _Visitors(), run_store=DefaultRunStore(), require_authenticated=False, csrf_exempt=True
    )
    response = await view(AsyncRequestFactory().get("/"), "t1")

    assert json.loads(response.content)["stopped"] == _STOPPED


async def test_a_call_an_earlier_run_left_open_takes_no_result() -> None:
    chat = _Chat()
    await chat.met_the_limit()
    _, thread = await chat.thread()
    chat.picks = ("c2",)
    await chat.run("r2", [*thread["messages"], _user("u2", "pick again")])
    calls = [c["id"] for m in await load_messages("t1") for c in m.get("toolCalls") or ()]
    assert calls == ["c1", "c2"]

    status, body = await chat.stop(_RESULT, run_id="r2")

    assert (status, body["calls"]) == (400, ["c1"])


async def test_a_queued_resume_reads_the_stored_results() -> None:
    class _Late:
        def enqueue(self, *args: Any, **kwargs: Any) -> str:
            return queue.enqueue(*args, **kwargs)

    stores = {"step_store": DefaultStepStore, "run_store": DefaultRunStore()}
    chat = _Chat(id="browser", firing_queue=_Late(), **stores)
    queue = WorkerQueue(AGUIHeadlessRunner(chat.server))
    chat.picks = ("c1",)
    await chat.post("r1", [_user("u1", "pick one")], detach=True)
    await queue.work()
    await chat.stop(_RESULT)

    await chat.post("r2", [_user("u2", "go on")], source="r1", detach=True)
    await queue.work()

    assert _read(chat.seen[-1]) == [*_READ, ("prompt", "go on")]


async def test_a_title_still_renames_the_thread() -> None:
    chat = _Chat()
    await chat.met_the_limit()

    renamed = await chat.thread("patch", {"title": "Colours"})
    assert renamed == (200, {"thread_id": "t1", "title": "Colours"})
    status, body = await chat.thread("patch", {"title": "Colours", "stopped": _STOPPED})
    assert (status, body) == (400, {"error": "send 'title' and 'stopped' in separate requests"})


async def test_a_result_is_taken_beside_a_tool_that_also_sent_the_model_text() -> None:
    chat = _Chat()
    chat.look = ToolReturn("seen", content="see this")
    await chat.met_the_limit("seen", "c1")

    assert (await chat.stop(_RESULT))[0] == 200

    _, thread = await chat.thread()
    await chat.run("r2", [*thread["messages"], _user("u2", "go on")])
    returned = {
        p.tool_call_id: p.content
        for m in chat.seen[-1]
        for p in m.parts
        if isinstance(p, ToolReturnPart)
    }
    assert returned == {"seen": "seen", "c1": "blue"}


async def test_a_call_left_open_with_no_prompt_since_takes_no_result() -> None:
    chat = _Chat()
    await chat.met_the_limit("c1", "c2")
    _, thread = await chat.thread()
    chat.picks = ("c3",)
    await chat.run("r2", [*thread["messages"], {**_RESULT, "id": "picked-2", "toolCallId": "c2"}])

    third = {**_RESULT, "id": "picked-3", "toolCallId": "c3"}
    status, body = await chat.stop(_RESULT, third, run_id="r2")

    assert (status, body.get("calls")) == (400, ["c1"])
    assert (await chat.stop(third, run_id="r2"))[0] == 200


async def test_the_thread_keeps_the_owner_a_run_gives_it(monkeypatch: pytest.MonkeyPatch) -> None:
    load, save = DefaultConversationStore.load, DefaultConversationStore.save
    owners: list[str | None] = []

    async def loads(self: Any, thread_id: str, *, request: Any) -> Any:
        stored = await load(self, thread_id, request=request)
        return stored and replace(stored, owner_id=None)

    async def saves(self: Any, conversation: Conversation, *, request: Any) -> None:
        owners.append(conversation.owner_id)
        await save(self, conversation, request=request)

    monkeypatch.setattr(DefaultConversationStore, "load", loads)
    monkeypatch.setattr(DefaultConversationStore, "save", saves)
    chat = _Chat()
    await chat.met_the_limit()
    await chat.stop(_RESULT)

    assert {*owners} == {"1"}


async def test_a_replay_that_follows_the_run_ends_with_the_stored_results() -> None:
    chat = _Chat(run_store=DefaultRunStore())
    await chat.met_the_limit()
    await chat.stop(_RESULT)
    replayed = await chat.replayed()
    live = chat.server._view.live_runs
    assert live is not None and live.open(AuthedAsyncRequestFactory().get("/"), "t1", "r1")

    assert await chat.replayed() == replayed
    assert replayed[-1]["content"] == "blue"
