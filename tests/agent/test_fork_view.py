from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import pytest
from asgiref.sync import iscoroutinefunction, sync_to_async
from django.contrib.sessions.backends.cache import SessionStore
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import Agent
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_ag_ui import ToolRegistry
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_agui_view import _ThreadStore
from tests.agent.test_queued_browser_start import _drain, _post, _route, _state
from tests.agent.test_resumed_history_through_the_view import _body, _user
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import authenticated_user


class _Model:
    """Answers each prompt, once ``gate`` opens, and counts the runs it was asked for."""

    def __init__(self) -> None:
        self.asked = 0
        self.gate = asyncio.Event()
        self.gate.set()

    def model(self) -> FunctionModel:
        async def stream(messages: list, info: AgentInfo) -> Any:
            self.asked += 1
            await self.gate.wait()
            yield f"answer {self.asked}"

        return FunctionModel(stream_function=stream)


class _Raced:
    """Answers the first question about ``t2`` as of before ``between`` ran, as a race does."""

    between: Any = None

    async def exists(self, thread_id: str, *, request: Any) -> bool:
        held = await super().exists(thread_id, request=request)  # ty: ignore[unresolved-attribute]
        if self.between is not None and thread_id == "t2":
            between, self.between = self.between, None
            await between()
        return held


class _RacedStore(_Raced, DefaultConversationStore):
    """Reads its rows afresh each time."""


class _RacedSessionStore(_Raced, DjangoSessionConversationStore):
    """Reads the session its request loaded."""


class _AskedTwiceStore(DefaultConversationStore):
    """Fails the second time it is asked whether the fork is stored."""

    asked = 0

    async def exists(self, thread_id: str, *, request: Any) -> bool:
        self.asked += thread_id == "t2"
        if self.asked == 2:
            raise RuntimeError("the store is down")
        return await super().exists(thread_id, request=request)


class _HungSecondLookStore(DefaultConversationStore):
    """Hangs on the second time it is asked whether the fork is stored, and says so."""

    def __init__(self) -> None:
        super().__init__()
        self.asked = 0
        self.hung = asyncio.Event()

    async def exists(self, thread_id: str, *, request: Any) -> bool:
        self.asked += thread_id == "t2"
        if self.asked == 2:
            self.hung.set()
            await asyncio.sleep(60)
        return await super().exists(thread_id, request=request)


class _SignedInStore(_ThreadStore):
    """Refuses to say what an anonymous caller holds."""

    async def exists(self, thread_id: str, *, request: Any) -> bool:
        raise AnonymousOperationError("sign in")


def _server(model: _Model, **overrides: Any) -> AGUIServer:
    options: dict[str, Any] = {
        "model": model.model(),
        "csrf_exempt": True,
        "conversation_store": DefaultConversationStore(),
        "step_store": DefaultStepStore,
        "run_store": DefaultRunStore(),
        "config": build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=120),
        "id": "browser",
        **overrides,
    }
    return AGUIServer(ToolRegistry(), **options)


def _turn(run_id: str, thread_id: str = "t1", *, detach: bool = False) -> Any:
    body = json.loads(_body([_user(f"u-{run_id}", f"ask {run_id}")], run_id=run_id))
    return _post(
        json.dumps(
            {**body, "threadId": thread_id, "forwardedProps": {"detach": detach}},
        ).encode()
    )


async def _fork(server: AGUIServer, run_id: str, thread_id: str, *, detach: bool = False) -> Any:
    return await _route(server, "fork")(_turn(run_id, thread_id, detach=detach), resume_from="r1")


async def _prompts(thread_id: str) -> list[Any] | None:
    row = await DefaultConversationStore().load(thread_id, request=_post(b"{}"))
    if row is None:
        return None
    return [message["content"] for message in row.messages if message["role"] == "user"]


async def _two_turns(server: AGUIServer) -> None:
    endpoint, resume = _route(server, "endpoint"), _route(server, "resume")
    await _drain(await endpoint(_turn("r1")))
    await _drain(await resume(_turn("r2"), resume_from="r1"))


def _new_session() -> str:
    session = SessionStore()
    session.create()
    return str(session.session_key)


def _refused(thread_id: str) -> dict[str, Any]:
    return {
        "error": "resuming that run would overwrite this thread",
        "run_id": "r1",
        "thread_id": thread_id,
    }


@pytest.mark.parametrize("detach", [False, True])
@pytest.mark.django_db(transaction=True)
async def test_a_fork_into_the_runs_own_thread_is_refused_and_every_turn_stays(
    detach: bool,
) -> None:
    model = _Model()
    server = _server(model)
    await _two_turns(server)
    store, request = DefaultConversationStore(), _post(b"{}")
    before = await store.load("t1", request=request)

    response = await _fork(server, "r3", "t1", detach=detach)

    assert response.status_code == 409
    assert json.loads(response.content) == _refused("t1")
    assert await store.load("t1", request=request) == before
    assert await _prompts("t1") == ["ask r1", "ask r2"]
    assert (model.asked, (await _state("t1")).last_run_id) == (2, "r2")


@pytest.mark.django_db(transaction=True)
async def test_a_fork_into_the_runs_own_thread_is_refused_with_no_run_store_too() -> None:
    server = _server(_Model(), run_store=None)
    await _two_turns(server)

    response = await _fork(server, "r3", "t1")

    assert (response.status_code, json.loads(response.content)) == (409, _refused("t1"))
    assert await _prompts("t1") == ["ask r1", "ask r2"]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_into_another_stored_thread_is_refused() -> None:
    server = _server(_Model())
    await _two_turns(server)
    await _drain(await _route(server, "endpoint")(_turn("r3", "t2")))

    response = await _fork(server, "r4", "t2")

    assert (response.status_code, json.loads(response.content)) == (409, _refused("t2"))
    assert await _prompts("t2") == ["ask r3"]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_into_a_new_thread_branches_there_and_leaves_the_source() -> None:
    server = _server(_Model())
    await _two_turns(server)

    response = await _fork(server, "r3", "t2")
    await _drain(response)

    assert response.status_code == 200
    assert await _prompts("t2") == ["ask r1", "ask r3"]
    assert await _prompts("t1") == ["ask r1", "ask r2"]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_an_earlier_run_still_rewrites_its_own_thread() -> None:
    server = _server(_Model())
    await _two_turns(server)

    response = await _route(server, "resume")(_turn("r3"), resume_from="r1")
    await _drain(response)

    assert response.status_code == 200
    assert await _prompts("t1") == ["ask r1", "ask r3"]


@pytest.mark.django_db(transaction=True)
async def test_a_pasted_image_comes_back_after_a_resume_of_an_earlier_run_cut_its_turn() -> None:
    server = _server(_Model())
    resume = _route(server, "resume")
    image = {"type": "data", "value": "aGk=", "mimeType": "image/png"}
    pasted = [{"type": "image", "source": image}]
    await _drain(await _route(server, "endpoint")(_turn("r1")))
    prompt = json.loads(_body([{**_user("u-r2", ""), "content": pasted}], run_id="r2"))
    await _drain(await resume(_post(json.dumps(prompt).encode()), resume_from="r1"))
    with_image = await _prompts("t1")

    await _drain(await resume(_turn("r3"), resume_from="r1"))
    cut = await _prompts("t1")
    await _drain(await resume(_turn("r4"), resume_from="r2"))

    assert with_image is not None and "aGk=" in json.dumps(with_image)
    assert cut == ["ask r1", "ask r3"]
    assert await _prompts("t1") == [*with_image, "ask r4"]


@pytest.mark.django_db(transaction=True)
async def test_another_persons_thread_of_the_same_id_refuses_no_fork() -> None:
    server = _server(_Model())
    await _two_turns(server)
    theirs = _turn("r9", "t2")
    theirs.user = authenticated_user(pk=2, username="other")
    await _drain(await _route(server, "endpoint")(theirs))

    response = await _fork(server, "r3", "t2")
    await _drain(response)

    assert response.status_code == 200
    assert await _prompts("t2") == ["ask r1", "ask r3"]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_asked_for_again_starts_when_its_thread_was_never_stored() -> None:
    server = _server(_Model())
    await _two_turns(server)
    await _drain(await _fork(server, "r3", "t2"))
    await DefaultConversationStore().delete("t2", request=_post(b"{}"))

    response = await _fork(server, "r4", "t2")
    await _drain(response)

    assert response.status_code == 200
    assert await _prompts("t2") == ["ask r1", "ask r4"]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_that_finds_the_thread_claimed_is_told_which_run_holds_it() -> None:
    model = _Model()
    server = _server(model)
    await _two_turns(server)
    model.gate.clear()

    first, second = await asyncio.gather(
        _fork(server, "r3", "t2", detach=True), _fork(server, "r4", "t2", detach=True)
    )

    won, lost = sorted((first, second), key=lambda response: response.status_code)
    winner = "r3" if won is first else "r4"
    assert (won.status_code, lost.status_code) == (200, 409)
    assert json.loads(lost.content) == {
        "error": "the thread has a run in progress",
        "thread_id": "t2",
        "run_id": winner,
    }
    model.gate.set()
    await _drain(won)
    assert await _prompts("t2") == ["ask r1", f"ask {winner}"]
    assert model.asked == 3


@pytest.mark.parametrize("detach", [False, True])
@pytest.mark.django_db(transaction=True)
async def test_a_fork_whose_thread_was_stored_before_its_claim_gives_the_claim_back(
    detach: bool,
) -> None:
    model, conversations = _Model(), _RacedStore()
    server = _server(model, conversation_store=conversations)
    await _two_turns(server)

    async def first_fork() -> None:
        await _drain(await _fork(server, "r3", "t2"))

    conversations.between = first_fork

    response = await _fork(server, "r4", "t2", detach=detach)
    await asyncio.sleep(0.1)

    assert (response.status_code, json.loads(response.content)) == (409, _refused("t2"))
    assert await _prompts("t2") == ["ask r1", "ask r3"]
    assert model.asked == 3
    state = await _state("t2")
    assert (state.status, state.last_run_id) == (ThreadRunStatus.IDLE, "r3")


@pytest.mark.django_db(transaction=True)
async def test_a_fork_losing_to_a_run_on_a_thread_stored_since_is_told_that_run() -> None:
    model, conversations = _Model(), _RacedStore()
    server = _server(model, conversation_store=conversations)
    await _two_turns(server)
    running: list[Any] = []

    async def fork_then_go_on() -> None:
        await _drain(await _fork(server, "r3", "t2"))
        model.gate.clear()
        running.append(await _route(server, "endpoint")(_turn("r5", "t2", detach=True)))

    conversations.between = fork_then_go_on

    response = await _fork(server, "r4", "t2")
    state = await _state("t2")
    model.gate.set()
    await _drain(running[0])

    assert (response.status_code, json.loads(response.content)["run_id"]) == (409, "r5")
    assert state.active_run_id == "r5"


@pytest.mark.django_db(transaction=True)
async def test_a_fork_whose_second_look_fails_gives_the_claim_back() -> None:
    model = _Model()
    server = _server(model, conversation_store=_AskedTwiceStore())
    await _two_turns(server)

    with pytest.raises(RuntimeError, match="the store is down"):
        await _fork(server, "r3", "t2")

    assert (model.asked, await _state("t2")) == (2, None)


@pytest.mark.django_db(transaction=True)
async def test_a_fork_cancelled_during_its_second_look_gives_the_claim_back() -> None:
    model, conversations = _Model(), _HungSecondLookStore()
    server = _server(model, conversation_store=conversations)
    await _two_turns(server)
    fork = asyncio.ensure_future(_fork(server, "r3", "t2"))
    await asyncio.wait_for(conversations.hung.wait(), timeout=10)

    fork.cancel()
    with pytest.raises(asyncio.CancelledError):
        await fork

    assert (model.asked, await _state("t2")) == (2, None)


@pytest.mark.django_db(transaction=True)
async def test_a_queued_fork_is_refused_under_its_claim_too_and_never_enqueued() -> None:
    holder: dict[str, WorkerQueue] = {}

    class _Late:
        def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
            return holder["queue"].enqueue(spec_name, params, actor=actor)

    model, conversations = _Model(), _RacedStore()
    server = _server(model, conversation_store=conversations, firing_queue=_Late())
    queue = holder["queue"] = WorkerQueue(AGUIHeadlessRunner(server))
    await _two_turns(server)

    async def first_fork() -> None:
        await _drain(await _fork(server, "r3", "t2"))

    held = await _fork(server, "r5", "t1", detach=True)
    conversations.between = first_fork
    raced = await _fork(server, "r4", "t2", detach=True)

    assert (held.status_code, json.loads(held.content)) == (409, _refused("t1"))
    assert (raced.status_code, json.loads(raced.content)) == (409, _refused("t2"))
    assert queue.enqueued == []
    assert await _prompts("t2") == ["ask r1", "ask r3"]
    state = await _state("t2")
    assert (state.status, state.last_run_id) == (ThreadRunStatus.IDLE, "r3")

    queued = await _fork(server, "r6", "t3", detach=True)
    await queue.work()

    assert (queued.status_code, json.loads(queued.content)["run_id"]) == (200, "r6")
    assert await _prompts("t3") == ["ask r1", "ask r6"]


@pytest.mark.django_db(transaction=True)
async def test_a_store_that_refuses_an_anonymous_caller_refuses_no_fork() -> None:
    store = _SignedInStore()
    server = _server(
        _Model(),
        conversation_store=store,
        run_store=None,
        step_store=lambda _request: DefaultStepStore(_post(b"{}")),
        require_authenticated=False,
    )
    factory = AsyncRequestFactory()
    body = {"content_type": "application/json"}
    asked = factory.post("/agent/", data=_body([_user("u1", "ask")], run_id="r1"), **body)
    again = factory.post("/agent/", data=_body([_user("u2", "more")], run_id="r2"), **body)
    await _drain(await _route(server, "endpoint")(asked))

    response = await _route(server, "fork")(again, resume_from="r1")

    assert response.status_code == 200
    await _drain(response)


@pytest.mark.django_db(transaction=True)
async def test_two_forks_at_once_both_run_with_no_run_store_and_the_last_save_stays() -> None:
    model = _Model()
    server = _server(model, run_store=None)
    await _two_turns(server)

    first, second = await _fork(server, "r3", "t2"), await _fork(server, "r4", "t2")
    await _drain(first)
    await _drain(second)

    assert (first.status_code, second.status_code, model.asked) == (200, 200, 4)
    assert await _prompts("t2") == ["ask r1", "ask r4"]


@pytest.mark.django_db(transaction=True)
async def test_a_session_store_cannot_see_at_the_claim_what_another_fork_saved() -> None:
    store = _RacedSessionStore()
    server = _server(_Model(), conversation_store=store)
    session = await sync_to_async(_new_session)()

    def turn(run_id: str, thread_id: str) -> Any:
        request = _turn(run_id, thread_id)
        request.session = SessionStore(session)
        return request

    async def first_fork() -> None:
        request = turn("r3", "t2")
        await _drain(await _route(server, "fork")(request, resume_from="r1"))
        await sync_to_async(request.session.save)()

    asked = turn("r1", "t1")
    await _drain(await _route(server, "endpoint")(asked))
    await sync_to_async(asked.session.save)()
    store.between = first_fork

    response = await _route(server, "fork")(turn("r4", "t2"), resume_from="r1")

    saved = await sync_to_async(SessionStore(session).load)()
    assert any("t2" in value for value in saved.values())
    assert response.status_code == 200
    await _drain(response)


@pytest.mark.django_db(transaction=True)
async def test_a_mount_with_no_conversation_store_forks_into_the_runs_own_thread() -> None:
    server = _server(_Model(), conversation_store=None)
    await _two_turns(server)

    response = await _fork(server, "r3", "t1")

    assert response.status_code == 200
    await _drain(response)


@pytest.mark.django_db(transaction=True)
async def test_the_fork_route_runs_the_mounts_own_agent() -> None:
    built: list[Agent] = []
    model = _Model()

    def factory(*_args: Any, **_options: Any) -> Agent:
        built.append(Agent(model.model()))
        return built[-1]

    server = _server(model, agent_factory=factory)
    fork = _route(server, "fork")
    await _two_turns(server)
    await _drain(await fork(_turn("r3", "t2"), resume_from="r1"))

    assert len(built) == 1


@pytest.mark.parametrize("csrf_exempt", [False, True])
def test_the_fork_route_is_async_and_answers_to_csrf_as_the_endpoint_does(
    csrf_exempt: bool,
) -> None:
    server = _server(_Model(), csrf_exempt=csrf_exempt)
    endpoint, fork = _route(server, "endpoint"), _route(server, "fork")

    assert iscoroutinefunction(fork)
    assert fork.csrf_exempt is endpoint.csrf_exempt is csrf_exempt
