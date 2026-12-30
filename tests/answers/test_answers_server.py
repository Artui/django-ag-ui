from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, StreamingHttpResponse
from django.test import AsyncRequestFactory
from django.urls import Resolver404, URLResolver
from django.urls.resolvers import RegexPattern
from django.utils import timezone
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)
from django_spec_agents import ToolGuardConfig, tool
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_mcp import MCPServer
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset, FunctionToolset

from django_ag_ui import AnswerSkill, AnswersServer, AnswerSubject
from django_ag_ui.agent import run_owner
from django_ag_ui.agent.types.throttle import Throttle
from django_ag_ui.answers.answer_key import answer_key
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.run_context_config import RunContextConfig
from tests.authed_request_factory import authenticated_user
from tests.move_the_clock_on import move_the_clock_on
from tests.stored_messages import load_messages, load_row, save_messages


class _Model:
    """Answers ``answer N`` on its Nth call, holding the end until ``release`` is set."""

    def __init__(self, *, hold: bool = False, fail: bool = False) -> None:
        self.calls: list[tuple[list[Any], AgentInfo]] = []
        self.release = asyncio.Event()
        self.fail = fail
        if not hold:
            self.release.set()

    def model(self) -> FunctionModel:
        async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
            self.calls.append((messages, info))
            if self.fail:
                raise RuntimeError("the model is down")
            yield f"answer {len(self.calls)}"
            await self.release.wait()

        return FunctionModel(stream_function=stream_fn)

    def seen(self, call: int = -1) -> str:
        messages, info = self.calls[call]
        return repr(messages) + repr(info.instructions)


class _Subjects:
    """Subject ``"42"`` at a version the test can change; anything else is not visible."""

    def __init__(self) -> None:
        self.version = "v1"
        self.context: str | None = None
        self.refused = False

    def __call__(self, request: HttpRequest, subject_id: str) -> AnswerSubject | None:
        if self.refused or subject_id not in ("42", "43"):
            return None
        return AnswerSubject(f"Event {subject_id}", self.version, self.context)


class _SharedRunStore(DefaultRunStore):
    """A run store that keys runs by thread id alone, as an unscoped store would."""

    def _owner(self, request: HttpRequest) -> str:
        return ""


class _SpyStore(DefaultConversationStore):
    """Records how many model calls had started when each delete arrived."""

    def __init__(self, model: _Model) -> None:
        super().__init__()
        self.model = model
        self.deleted_at: list[int] = []

    async def delete(self, thread_id: str, *, request: HttpRequest) -> None:
        self.deleted_at.append(len(self.model.calls))
        await super().delete(thread_id, request=request)


class _Refuse(Throttle):
    def consume(self, request: HttpRequest) -> int | None:
        return 30


def _server(
    model: _Model,
    subjects: _Subjects | None = None,
    run_store: DefaultRunStore | None = None,
    **kwargs: Any,
) -> AnswersServer:
    kwargs.setdefault("config", build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300))
    kwargs.setdefault("conversation_store", DefaultConversationStore())
    skill = AnswerSkill("explain", "Explain {label}.", subjects or _Subjects())
    return AnswersServer(
        ToolRegistry(),
        skills=[skill],
        model=model.model(),
        csrf_exempt=True,
        run_store=run_store or DefaultRunStore(),
        **kwargs,
    )


def _route(server: AnswersServer, name: str) -> Any:
    patterns, _, _ = server.urls
    return next(p for p in patterns if p.name == name).callback


_SSE = {"Accept": "text/event-stream"}


def _request(
    method: str, path: str, user: int = 1, body: Any = None, headers: Any = None
) -> HttpRequest:
    factory = AsyncRequestFactory()
    if method == "POST":
        request = factory.post(path, data=json.dumps(body), content_type="application/json")
    else:
        request = factory.generic(method, path, headers=headers)
    request.user = authenticated_user(pk=user)
    return request


async def _get(server: AnswersServer, subject: str = "42", user: int = 1) -> Any:
    request = _request("GET", f"/answers/explain/?subject={subject}", user)
    return await _route(server, "answer")(request, skill="explain")


async def _post(server: AnswersServer, user: int = 1, **body: Any) -> Any:
    body.setdefault("subject", "42")
    request = _request("POST", "/answers/explain/", user, body)
    return await _route(server, "answer")(request, skill="explain")


async def _drain(response: StreamingHttpResponse) -> str:
    chunks = [c if isinstance(c, str) else c.decode() async for c in response]  # ty: ignore[not-iterable]
    return "".join(chunks)


async def _started(response: StreamingHttpResponse) -> Any:
    stream = response.streaming_content
    async for chunk in stream:  # ty: ignore[not-iterable]
        if "answer" in (chunk if isinstance(chunk, str) else chunk.decode()):
            return stream
    raise AssertionError("the run never spoke")


async def _settled(server: AnswersServer, user: int = 1) -> dict[str, Any]:
    for _ in range(300):
        response = await _get(server, user=user)
        if response.status_code != 200 or json.loads(response.content)["status"] != "running":
            return {"status": response.status_code, **json.loads(response.content)}
        await asyncio.sleep(0.01)
    raise AssertionError("the answer never settled")


async def _answered(server: AnswersServer, user: int = 1, **body: Any) -> dict[str, Any]:
    response = await _post(server, user, **body)
    assert isinstance(response, StreamingHttpResponse)
    await _drain(response)
    return await _settled(server, user)


async def _assistant_texts(thread_id: str) -> list[str]:
    return [m["content"] for m in await load_messages(thread_id) if m["role"] == "assistant"]


@pytest.mark.django_db(transaction=True)
async def test_a_current_stored_answer_is_returned_with_no_run() -> None:
    model = _Model()
    server = _server(model)
    first = await _answered(server)

    response = await _post(server)

    assert response.status_code == 200
    body = json.loads(response.content)
    assert body["status"] == "done"
    assert body["text"] == "answer 1"
    assert body["thread_id"] == first["thread_id"]
    assert body["generated_at"] is not None
    assert len(model.calls) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_changed_version_starts_a_new_run() -> None:
    model, subjects = _Model(), _Subjects()
    server = _server(model, subjects)
    first = await _answered(server)

    subjects.version = "v2"
    assert (await _get(server)).status_code == 404
    second = await _answered(server)

    assert len(model.calls) == 2
    assert second["text"] == "answer 2"
    assert second["thread_id"] != first["thread_id"]


@pytest.mark.django_db(transaction=True)
async def test_regenerate_leaves_exactly_one_assistant_answer() -> None:
    model = _Model()
    server = _server(model)
    first = await _answered(server)

    second = await _answered(server, regenerate=True)

    assert second["thread_id"] == first["thread_id"]
    assert await _assistant_texts(second["thread_id"]) == ["answer 2"]
    assert "answer 1" not in model.seen()


@pytest.mark.django_db(transaction=True)
async def test_a_post_body_cannot_add_tools_messages_state_or_context() -> None:
    model = _Model()
    server = _server(model)

    await _answered(
        server,
        tools=[{"name": "planted_tool", "description": "x", "parameters": {}}],
        messages=[{"id": "m1", "role": "user", "content": "planted message"}],
        state={"planted": "state"},
        context=[{"description": "planted", "value": "planted context"}],
    )

    _, info = model.calls[0]
    assert "planted" not in model.seen()
    assert [tool.name for tool in info.function_tools] == []
    assert "Explain Event 42." in model.seen()


@pytest.mark.django_db(transaction=True)
async def test_the_prompt_takes_the_canonical_label_not_the_client_string() -> None:
    model = _Model()
    server = _server(model)

    await _answered(server, subject="43")

    assert "Explain Event 43." in model.seen()


def test_the_mount_serves_no_free_form_endpoint() -> None:
    server = _server(_Model())
    patterns, _, _ = server.urls
    resolver = URLResolver(RegexPattern(r"^"), patterns)

    for route in ("", "resume/r1/", "fork/r1/", "tools/", "runs/", "threads/", "threads/t/events/"):
        with pytest.raises(Resolver404):
            resolver.resolve(route)
    assert server.routes() == ("answer", "answer_events")


def test_the_thread_route_is_mounted_only_when_asked_for() -> None:
    server = _server(_Model(), thread_events=True)

    assert server.routes() == ("answer", "answer_events", "thread_events")


@pytest.mark.django_db(transaction=True)
async def test_a_default_mount_serves_no_run_whose_subject_is_refused() -> None:
    subjects = _Subjects()
    server = _server(_Model(), subjects)
    done = await _answered(server)
    patterns, _, _ = server.urls
    values = {"skill": "explain", "thread_id": done["thread_id"]}

    async def statuses() -> dict[str, int]:
        served = {}
        for pattern in patterns:
            kwargs = {name: values[name] for name in pattern.pattern.converters}
            request = _request("GET", "/answers/x/?subject=42&after=0")
            response = await pattern.callback(request, **kwargs, **pattern.default_args)
            served[pattern.name] = response.status_code
        return served

    before = await statuses()
    subjects.refused = True
    after = await statuses()

    assert set(before.values()) == {200}
    assert set(after.values()) == {404}


@pytest.mark.django_db(transaction=True)
async def test_the_thread_route_checks_the_owner_and_not_the_subject() -> None:
    subjects = _Subjects()
    server = _server(_Model(), subjects, thread_events=True)
    done = await _answered(server)
    subjects.refused = True

    owner, other = [
        await _route(server, "thread_events")(
            _request("GET", "/answers/threads/x/events/?after=0", user=user),
            thread_id=done["thread_id"],
        )
        for user in (1, 2)
    ]

    assert (owner.status_code, other.status_code) == (200, 404)


@pytest.mark.django_db(transaction=True)
async def test_a_second_post_while_running_is_409_and_events_can_be_followed() -> None:
    model = _Model(hold=True)
    store = _SpyStore(model)
    server = _server(model, conversation_store=store, thread_events=True)
    stream = await _started(await _post(server))
    deletes_before = list(store.deleted_at)

    busy = await _post(server, regenerate=True)
    deletes_after = list(store.deleted_at)
    running = json.loads((await _get(server)).content)
    events = _request("GET", "/answers/threads/x/events/?after=0")
    followed = await _route(server, "thread_events")(events, thread_id=running["thread_id"])
    model.release.set()
    async for _chunk in stream:
        pass

    assert busy.status_code == 409
    assert json.loads(busy.content) == {
        "error": "the answer is being generated",
        "thread_id": running["thread_id"],
    }
    assert deletes_after == deletes_before
    assert running["status"] == "running"
    assert followed.status_code == 200
    assert len(model.calls) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_finished_answer_replays_from_the_run_store_alone() -> None:
    server = _server(_Model(), thread_events=True)
    done = await _answered(server)
    assert server._step_store is None

    events = _request("GET", "/answers/threads/x/events/?after=0", headers=_SSE)
    response = await _route(server, "thread_events")(events, thread_id=done["thread_id"])
    replayed = [
        json.loads(line[6:])
        for line in (await _drain(response)).splitlines()
        if line.startswith("data: ")
    ]

    assert replayed[0]["type"] == "RUN_STARTED"
    assert replayed[-1]["type"] == "RUN_FINISHED"
    assert "answer 1" in "".join(event.get("delta", "") for event in replayed)


@pytest.mark.django_db(transaction=True)
async def test_another_users_get_for_the_same_skill_and_subject_is_404() -> None:
    server = _server(_Model())
    await _answered(server, user=1)

    response = await _get(server, user=2)

    assert response.status_code == 404


@pytest.mark.django_db(transaction=True)
async def test_a_subject_callable_returning_none_answers_404() -> None:
    model = _Model()
    server = _server(model)

    get = await _get(server, subject="7")
    post = await _post(server, subject="7")

    assert (get.status_code, post.status_code) == (404, 404)
    assert model.calls == []


@pytest.mark.django_db(transaction=True)
async def test_another_users_events_for_a_live_answer_is_404() -> None:
    model = _Model(hold=True)
    server = _server(model, thread_events=True)
    stream = await _started(await _post(server, user=1))
    key = json.loads((await _get(server, user=1)).content)["thread_id"]

    events = _request("GET", "/answers/threads/x/events/?after=0", user=2)
    response = await _route(server, "thread_events")(events, thread_id=key)
    model.release.set()
    async for _chunk in stream:
        pass

    assert response.status_code == 404


@pytest.mark.django_db(transaction=True)
async def test_another_users_post_is_never_409_from_a_live_answer() -> None:
    model = _Model(hold=True)
    server = _server(model, run_store=_SharedRunStore())
    stream = await _started(await _post(server, user=1))

    other = await _post(server, user=2)
    model.release.set()
    async for _chunk in stream:
        pass

    assert isinstance(other, StreamingHttpResponse)
    await _drain(other)
    assert len(model.calls) == 2


@pytest.mark.django_db(transaction=True)
async def test_a_failed_answer_is_not_served_and_the_next_post_runs_afresh() -> None:
    model = _Model(fail=True)
    server = _server(model)
    await _drain(await _post(server))
    failed = await _settled(server)

    model.fail = False
    second = await _answered(server)

    assert failed["status"] == 404
    assert await _assistant_texts(second["thread_id"]) == ["answer 2"]


@pytest.mark.django_db(transaction=True)
async def test_a_stored_answer_without_assistant_text_is_404() -> None:
    server = _server(_Model())
    done = await _answered(server)
    textless = [
        {"id": "u", "role": "user", "content": "Explain Event 42."},
        {"id": "a", "role": "assistant", "content": None, "toolCalls": []},
    ]
    await save_messages(done["thread_id"], textless)

    assert (await _get(server)).status_code == 404


@pytest.mark.django_db(transaction=True)
async def test_generated_at_survives_a_pruned_run_log() -> None:
    server = _server(_Model())
    before = timezone.now()
    await _answered(server)
    after = timezone.now()
    await StoredRunEvent.objects.all().adelete()

    body = json.loads((await _get(server)).content)

    assert body["status"] == "done"
    assert before <= datetime.fromisoformat(body["generated_at"]) <= after


async def _strip_record(thread_id: str) -> None:
    messages = await load_messages(thread_id)
    await save_messages(thread_id, [m for m in messages if m["role"] != "developer"])


@pytest.mark.django_db(transaction=True)
async def test_an_answer_stored_before_the_record_reads_the_run_log() -> None:
    server = _server(_Model())
    done = await _answered(server)
    await _strip_record(done["thread_id"])
    logged = await StoredRunEvent.objects.order_by("-seq").afirst()

    body = json.loads((await _get(server)).content)

    assert logged is not None
    assert (body["text"], body["degraded"], body["run_id"]) == ("answer 1", False, None)
    assert body["generated_at"] == logged.created_at.isoformat()
    await StoredRunEvent.objects.all().adelete()
    assert json.loads((await _get(server)).content)["generated_at"] is None


async def _ids(thread_id: str) -> tuple[str | None, str]:
    state = await DefaultRunStore().get(thread_id, request=_request("GET", "/"))
    answer = [m for m in await load_messages(thread_id) if m["role"] == "assistant"][-1]
    return None if state is None else state.last_run_id, answer["id"]


@pytest.mark.django_db(transaction=True)
async def test_every_done_body_names_its_run_and_message() -> None:
    server = _server(_Model())
    done = await _answered(server)
    run_id, message_id = await _ids(done["thread_id"])

    posted = json.loads((await _post(server)).content)

    assert run_id is not None
    for body in (done, posted):
        assert (body["run_id"], body["message_id"]) == (run_id, message_id)


@pytest.mark.django_db(transaction=True)
async def test_a_running_body_names_its_run_and_no_message() -> None:
    model = _Model(hold=True)
    server = _server(model)
    stream = await _post(server)
    await _started(stream)

    body = json.loads((await _get(server)).content)
    state = await DefaultRunStore().get(body["thread_id"], request=_request("GET", "/"))

    assert state is not None
    assert (body["status"], body["text"], body["message_id"]) == ("running", "", None)
    assert body["run_id"] == state.active_run_id is not None
    model.release.set()
    async for _ in stream:
        pass


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["answer_events", "thread_events"])
async def test_a_per_principal_record_never_shows_in_a_replay(route: str) -> None:
    server = _server(_Model(), thread_events=True)
    done = await _answered(server)
    messages = await load_messages(done["thread_id"])
    assert any(m["id"] == "ag-ui-answers-shared-run" for m in messages)

    if route == "answer_events":
        request = _request("GET", "/answers/explain/events/?subject=42&after=0", headers=_SSE)
        response = await _route(server, route)(request, skill="explain", follow=True)
    else:
        request = _request("GET", f"/threads/{done['thread_id']}/events/?after=0", headers=_SSE)
        response = await _route(server, route)(request, thread_id=done["thread_id"])
    replayed = await asyncio.wait_for(_drain(response), timeout=10)

    assert "answer 1" in replayed
    assert "ag-ui-answers-shared-run" not in replayed
    assert "failed_tools" not in replayed


@pytest.mark.django_db(transaction=True)
async def test_the_subject_context_reaches_the_model_as_untrusted_context() -> None:
    model, subjects = _Model(), _Subjects()
    subjects.context = "kickoff at noon"
    server = _server(model, subjects)

    await _answered(server)

    assert "kickoff at noon" in model.seen()
    assert "untrusted-client-context" in model.seen()


@pytest.mark.django_db(transaction=True)
async def test_under_tool_delivery_the_context_tool_survives_the_read_only_filter() -> None:
    model, subjects = _Model(), _Subjects()
    subjects.context = "kickoff at noon"
    config = build_ag_ui_config(
        heartbeat_seconds=0,
        run_timeout_seconds=300,
        run_context=RunContextConfig(
            client_context=True, attachment_manifest=False, max_chars=20000, delivery="tool"
        ),
    )
    server = _server(model, subjects, config=config)

    await _answered(server)

    _, info = model.calls[0]
    assert [tool.name for tool in info.function_tools] == ["get_client_context"]


@pytest.mark.django_db(transaction=True)
async def test_a_regenerate_never_deletes_the_stored_answer() -> None:
    model = _Model()
    store = _SpyStore(model)
    server = _server(model, conversation_store=store)
    await _answered(server)

    await _answered(server, regenerate=True)

    assert store.deleted_at == []
    assert len(model.calls) == 2


async def _ended(
    server: AnswersServer, model: _Model, how: str, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs a regenerate that ends ``how``, never completing."""
    asked = len(model.calls)
    model.fail = how == "failed"
    model.release.clear()
    response = await _post(server, regenerate=True)
    if how == "failed" or how == "timed_out":
        draining = asyncio.ensure_future(_drain(response))
        async with asyncio.timeout(10):
            while len(model.calls) == asked:
                await asyncio.sleep(0.01)
        if how == "timed_out":
            move_the_clock_on(monkeypatch, 60)
        await asyncio.wait_for(draining, timeout=10)
        return
    stream = await _started(response)
    if how == "disconnected":
        await stream.aclose()
        return
    assert await server.request_cancel(key, request=_request("POST", "/", body={}))
    await asyncio.wait_for(_drain_rest(stream), timeout=10)


async def _drain_rest(stream: Any) -> None:
    async for _chunk in stream:
        pass


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("how", ["failed", "timed_out", "cancelled", "disconnected"])
async def test_a_failed_regenerate_keeps_the_previous_answer(
    how: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_owner, "_WATCH_SECONDS", 0.01)  # how often a cancel is looked for
    model = _Model()
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=60)
    server = _server(model, config=config)
    first = await _answered(server)

    await _ended(server, model, how, first["thread_id"], monkeypatch)
    kept = await _settled(server)
    posted = await _post(server)

    assert len(model.calls) == 2
    assert (first["status"], first["text"]) == ("done", "answer 1")
    assert kept == first
    assert json.loads(posted.content) == first


async def _fail_a_regenerate(server: AnswersServer, model: _Model) -> str:
    model.fail = True
    await asyncio.wait_for(_drain(await _post(server, regenerate=True)), timeout=10)
    state = await DefaultRunStore().get(
        json.loads((await _post(server)).content)["thread_id"], request=_request("GET", "/")
    )
    assert state is not None and state.last_run_id is not None
    return state.last_run_id


@pytest.mark.django_db(transaction=True)
async def test_the_record_of_the_run_that_saved_an_answer_is_not_part_of_it() -> None:
    server = _server(_Model())
    first = await _answered(server)

    row = await load_row(first["thread_id"])

    kinds = [message.get("activityType", message["role"]) for message in row]
    assert kinds == ["user", "ag_ui.saved_run", "assistant", "developer"]
    assert json.loads((await _get(server)).content) == first
    assert "saved_run" not in json.dumps(first)


@pytest.mark.django_db(transaction=True)
async def test_a_legacy_partial_stays_refused() -> None:
    model = _Model()
    server = _server(model)
    first = await _answered(server)
    failed_run = await _fail_a_regenerate(server, model)
    messages = await load_messages(first["thread_id"])
    messages[-1]["metadata"]["answer_record"]["run_id"] = failed_run
    del messages[-1]["metadata"]["answer_record"]["completed"]
    await save_messages(first["thread_id"], messages)

    assert (await _get(server)).status_code == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("dated", [True, False])
async def test_a_kept_answer_never_dates_itself_by_the_failed_run(dated: bool) -> None:
    model = _Model()
    server = _server(model)
    first = await _answered(server)
    messages = await load_messages(first["thread_id"])
    if dated:
        del messages[-1]["metadata"]["answer_record"]["generated_at"]
    else:
        messages = messages[:-1]
    await save_messages(first["thread_id"], messages)
    await _fail_a_regenerate(server, model)

    body = json.loads((await _get(server)).content)

    assert (body["status"], body["text"], body["generated_at"]) == ("done", "answer 1", None)


@pytest.mark.django_db(transaction=True)
async def test_a_record_without_a_date_reads_its_own_runs_log() -> None:
    server = _server(_Model())
    first = await _answered(server)
    messages = await load_messages(first["thread_id"])
    del messages[-1]["metadata"]["answer_record"]["generated_at"]
    await save_messages(first["thread_id"], messages)
    logged = await StoredRunEvent.objects.order_by("-seq").afirst()

    body = json.loads((await _get(server)).content)

    assert logged is not None
    assert body["generated_at"] == logged.created_at.isoformat()


@pytest.mark.django_db(transaction=True)
async def test_a_cancelled_first_run_serves_no_answer() -> None:
    model = _Model(hold=True)
    server = _server(model)
    stream = await _started(await _post(server))

    await stream.aclose()
    settled = await _settled(server)

    assert settled["status"] == 404
    assert len(model.calls) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_shared_failed_regenerate_keeps_the_answer_for_every_reader() -> None:
    def shared(subject_id: str) -> AnswerSubject:
        return AnswerSubject("Public 42", "v1", id="event:42")

    model = _Model()
    skill = AnswerSkill(
        "explain",
        "Explain {label}.",
        _Subjects(),
        shared_subject=shared,
        can_regenerate=lambda request: True,
    )
    server = AnswersServer(
        ToolRegistry(),
        skills=[skill],
        model=model.model(),
        csrf_exempt=True,
        run_store=DefaultRunStore(),
        conversation_store=DefaultConversationStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
        id="answers-test",
    )
    first = await _answered(server, user=1)

    model.fail = True
    await asyncio.wait_for(_drain(await _post(server, 1, regenerate=True)), timeout=10)
    other = await _settled(server, user=2)

    assert first["text"] == "answer 1"
    assert (other["status"], other.get("text"), other.get("run_id")) == (
        "done",
        "answer 1",
        first["run_id"],
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", ["answer_events", "thread_events"])
async def test_following_a_regenerate_replays_no_previous_answer(route: str) -> None:
    model = _Model()
    server = _server(model, thread_events=True)
    first = await _answered(server)
    messages = await load_messages(first["thread_id"])
    old_turn = next(m["id"] for m in messages if m["role"] == "user")
    model.release.clear()
    stream = await _started(await _post(server, regenerate=True))

    if route == "answer_events":
        request = _request("GET", "/answers/explain/events/?subject=42&after=0", headers=_SSE)
        response = await _route(server, route)(request, skill="explain", follow=True)
    else:
        request = _request("GET", f"/threads/{first['thread_id']}/events/?after=0", headers=_SSE)
        response = await _route(server, route)(request, thread_id=first["thread_id"])
    frames = response.streaming_content
    snapshot: dict[str, Any] = {}
    async for chunk in frames:
        text = chunk if isinstance(chunk, str) else chunk.decode()
        event = json.loads(text.split("data: ", 1)[1])
        if event["type"] == "MESSAGES_SNAPSHOT":
            snapshot = event
            break
    await frames.aclose()
    model.release.set()
    await _drain_rest(stream)

    ids = [m["id"] for m in snapshot["messages"]]
    assert "answer 1" not in json.dumps(snapshot)
    assert old_turn not in ids
    assert "Explain Event 42." in json.dumps(snapshot)


def _look(*, a: int) -> dict[str, Any]:
    return {"a": a}


def _write(*, a: int) -> dict[str, Any]:
    return {"a": a}


def _bridge() -> MCPServer:
    reads = Parameters.of(Parameter("a", "integer", required=True))
    allowed = [Unrestricted()]
    bridge = MCPServer(name="answers")
    selector = SelectorSpec(
        kind=SelectorKind.RETRIEVE, selector=_look, reads=reads, permissions=allowed
    )
    service = ServiceSpec(service=_write, reads=reads, permissions=allowed, atomic=False)
    bridge.register_tool(selector, name="look", description="Look.")
    bridge.register_tool(service, name="write", description="Write.")
    return bridge


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("named", "offered"), [([], ["look"]), (["look"], ["look"])])
async def test_a_bridged_selector_reaches_an_answer_run_by_its_read_only_hint(
    named: list[str], offered: list[str]
) -> None:
    model = _Model()
    server = _server(model, mcp_server=_bridge(), read_only_tools=named)

    await _answered(server)

    _, info = model.calls[0]
    assert [tool.name for tool in info.function_tools] == offered


@pytest.mark.django_db(transaction=True)
async def test_only_read_only_tools_reach_an_answer_run() -> None:
    def lookup() -> str:
        return "found"

    def write_it() -> str:
        return "written"

    model = _Model()
    toolset = FunctionToolset([lookup, write_it])
    server = _server(model, toolsets=[toolset], read_only_tools=["lookup"])

    await _answered(server)

    _, info = model.calls[0]
    assert [tool.name for tool in info.function_tools] == ["lookup"]


def _guarded(**guard: Any) -> Any:
    return build_ag_ui_config(
        heartbeat_seconds=0,
        run_timeout_seconds=300,
        tool_guard=ToolGuardConfig(enabled=True, **guard),
    )


def _destructive_registry() -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry, destructive=True)
    def purge(target: str) -> str:
        """Purge a thing."""
        return target

    return registry


@pytest.mark.parametrize(
    ("registry", "guard", "named"),
    [
        (_destructive_registry(), {}, "purge"),
        (ToolRegistry(), {"require_approval": frozenset({"peek"})}, "peek"),
    ],
)
def test_a_gated_tool_named_read_only_is_refused_at_construction(
    registry: ToolRegistry, guard: dict[str, Any], named: str
) -> None:
    with pytest.raises(ImproperlyConfigured, match=f"read_only_tools names {named!r}"):
        AnswersServer(
            registry,
            skills=[AnswerSkill("explain", "Explain {label}.", _Subjects())],
            conversation_store=DefaultConversationStore(),
            run_store=DefaultRunStore(),
            model=_Model().model(),
            read_only_tools=[named],
            config=_guarded(**guard),
        )


@pytest.mark.parametrize(
    "config",
    [_guarded(exempt=frozenset({"purge"})), build_ag_ui_config()],
)
def test_an_exempt_or_unguarded_destructive_tool_may_be_named(config: Any) -> None:
    AnswersServer(
        _destructive_registry(),
        skills=[AnswerSkill("explain", "Explain {label}.", _Subjects())],
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        model=_Model().model(),
        read_only_tools=["purge"],
        config=config,
    )


def _mutate(a: int) -> str:
    raise AssertionError("a gated call ran")


def _calling(name: str, seen: list[Any]) -> FunctionModel:
    async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
        returns = [
            part
            for message in messages
            for part in getattr(message, "parts", [])
            if part.part_kind == "tool-return"
        ]
        if returns:
            seen.extend(returns)
            yield "answered without it"
        else:
            yield {0: DeltaToolCall(name=name, json_args='{"a": 1}', tool_call_id="call-1")}

    return FunctionModel(stream_function=stream_fn)


def _mutating_toolset() -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(_mutate, name="mutate", metadata={"annotations": {"readOnlyHint": False}})
    return toolset


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("name", "source"),
    [("mutate", {"toolsets": [_mutating_toolset()]}), ("write", {"mcp_server": _bridge()})],
)
async def test_a_gated_call_fails_and_the_answer_run_finishes(
    name: str, source: dict[str, Any]
) -> None:
    seen: list[Any] = []
    server = AnswersServer(
        ToolRegistry(),
        skills=[AnswerSkill("explain", "Explain {label}.", _Subjects())],
        model=_calling(name, seen),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        read_only_tools=[name],
        config=_guarded(),
        **source,
    )

    response = await _post(server)
    wire = await asyncio.wait_for(_drain(response), timeout=10)
    settled = await _settled(server)

    assert (settled["status"], settled.get("text")) == ("done", "answered without it")
    assert "cannot ask for approval" in seen[0].model_response_str()
    assert '"type":"interrupt"' not in wire
    assert "cannot ask for approval" in wire


def _defer_me(a: int) -> str:
    raise CallDeferred


def _deferring_server(
    defers_from_run: int, seen: list[Any], external: bool = False, **skill: Any
) -> AnswersServer:
    runs: list[int] = []

    async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
        if any(isinstance(p, ToolReturnPart) for p in messages[-1].parts):
            seen.append(messages[-1])
            yield f"answered around it {len(runs)}"
            return
        runs.append(1)
        if len(runs) < defers_from_run:
            yield "answer 1"
        else:
            yield "partial before the call"
            yield {1: DeltaToolCall(name="defer_me", json_args='{"a": 1}', tool_call_id="c1")}

    read_only = {"annotations": {"readOnlyHint": True}}
    toolset: Any = FunctionToolset()
    toolset.add_function(_defer_me, name="defer_me", metadata=read_only)
    if external:
        toolset = ExternalToolset([ToolDefinition(name="defer_me", metadata=read_only)])
    return AnswersServer(
        ToolRegistry(),
        skills=[AnswerSkill("explain", "Explain {label}.", _Subjects(), **skill)],
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        toolsets=[toolset],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
        id="answers-test",
    )


def _shared(subject_id: str) -> AnswerSubject:
    return AnswerSubject("Public 42", "v1", id="event:42")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("external", [False, True], ids=["raises", "external"])
@pytest.mark.parametrize("skill", [{}, {"shared_subject": _shared}], ids=["own", "shared"])
async def test_a_first_run_whose_call_defers_completes_degraded(
    skill: dict[str, Any], external: bool
) -> None:
    seen: list[Any] = []
    server = _deferring_server(1, seen, external, **skill)

    await asyncio.wait_for(_drain(await _post(server)), timeout=10)
    settled = await _settled(server)

    assert (settled["status"], settled.get("text")) == ("done", "answered around it 1")
    assert settled["degraded"] is True
    assert "cannot wait for a deferred result" in seen[0].parts[0].model_response_str()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "skill",
    [{}, {"shared_subject": _shared, "can_regenerate": lambda request: True}],
    ids=["own", "shared"],
)
async def test_a_regenerate_whose_call_defers_serves_its_own_completed_answer(
    skill: dict[str, Any],
) -> None:
    server = _deferring_server(2, [], **skill)
    first = await _answered(server)

    await asyncio.wait_for(_drain(await _post(server, regenerate=True)), timeout=10)
    settled = await _settled(server)

    assert (first["status"], first["text"]) == ("done", "answer 1")
    assert (settled["status"], settled.get("text"), settled.get("degraded")) == (
        "done",
        "answered around it 2",
        True,
    )
    assert settled["run_id"] != first["run_id"]


@pytest.mark.django_db(transaction=True)
async def test_the_throttle_applies_to_every_post_and_not_to_get() -> None:
    model = _Model()
    server = _server(model, throttle=_Refuse())

    post = await _post(server, subject="7")
    get = await _get(server, subject="7")

    assert post.status_code == 429
    assert get.status_code == 404


@pytest.mark.parametrize(
    ("method", "body", "status"),
    [
        ("PUT", None, 405),
        ("GET", None, 400),
        ("POST", "not json", 400),
        ("POST", ["42"], 400),
        ("POST", {"subject": 42}, 400),
    ],
)
async def test_a_malformed_request_is_refused(method: str, body: Any, status: int) -> None:
    server = _server(_Model())
    if method == "POST" and body == "not json":
        request = AsyncRequestFactory().post("/a/", data="{", content_type="application/json")
        request.user = authenticated_user()
    else:
        request = _request(method, "/answers/explain/", body=body)

    response = await _route(server, "answer")(request, skill="explain")

    assert response.status_code == status


async def test_an_unknown_skill_is_404_and_an_anonymous_caller_is_refused() -> None:
    server = _server(_Model())
    unknown = await _route(server, "answer")(_request("GET", "/?subject=42"), skill="nope")
    anonymous = AsyncRequestFactory().get("/?subject=42")

    refused = await _route(server, "answer")(anonymous, skill="explain")

    assert unknown.status_code == 404
    assert refused.status_code in (401, 403)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"run_store": None}, "needs run_store="),
        ({"conversation_store": None}, "needs run_store= and conversation_store="),
        ({"connectors": object()}, "does not take connectors"),
        ({"step_store": object()}, "does not take step_store"),
        ({"firing_queue": object()}, "does not take firing_queue"),
        ({"step_store": object(), "firing_queue": object()}, "firing_queue, step_store"),
    ],
)
def test_the_mount_refuses_what_an_answer_cannot_use(kwargs: dict[str, Any], message: str) -> None:
    base: dict[str, Any] = {
        "skills": [AnswerSkill("explain", "Explain {label}.", _Subjects())],
        "conversation_store": DefaultConversationStore(),
        "run_store": DefaultRunStore(),
    }

    with pytest.raises(ImproperlyConfigured, match=message):
        AnswersServer(ToolRegistry(), **{**base, **kwargs})


def test_skills_are_checked_at_construction() -> None:
    subjects = _Subjects()
    with pytest.raises(ImproperlyConfigured, match="one URL segment"):
        AnswerSkill("a/b", "Explain {label}.", subjects)
    with pytest.raises(ImproperlyConfigured, match="no {label}"):
        AnswerSkill("explain", "Explain it.", subjects)
    with pytest.raises(ImproperlyConfigured, match="repeat a name"):
        AnswersServer(
            ToolRegistry(),
            skills=[AnswerSkill("x", "{label}", subjects), AnswerSkill("x", "{label}", subjects)],
            conversation_store=DefaultConversationStore(),
            run_store=DefaultRunStore(),
        )


def test_a_changed_prompt_changes_the_key() -> None:
    subjects = _Subjects()
    before = AnswerSkill("explain", "Explain {label}.", subjects)
    after = AnswerSkill("explain", "Explain {label} briefly.", subjects)

    assert answer_key("1", "explain", before.revision_for(""), "42", "v1") != answer_key(
        "1", "explain", after.revision_for(""), "42", "v1"
    )


@pytest.mark.django_db(transaction=True)
async def test_a_listed_answer_previews_its_text_not_its_record() -> None:
    store = DefaultConversationStore()
    server = _server(_Model(), conversation_store=store)
    await _answered(server)

    listed = await store.list(request=_request("GET", "/"))

    assert [meta.preview for meta in listed] == ["answer 1"]
