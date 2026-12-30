from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, StreamingHttpResponse
from django.urls import URLResolver
from django.urls.resolvers import RegexPattern
from django_service_specs import (
    ActingFor,
    Impersonating,
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
)
from django_spec_agents import AgentDeps, ToolGuardConfig
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import (
    StoredConversation,
    StoredRunLog,
    StoredThreadRun,
)
from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_mcp import MCPServer
from pydantic_ai import RunContext
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import CombinedToolset, FunctionToolset

from django_ag_ui import AnswerSkill, AnswersServer, AnswerSubject
from django_ag_ui.agent.system_prompt import DEFAULT_SYSTEM_PROMPT
from django_ag_ui.answers.answer_key import answer_key
from django_ag_ui.answers.shared_run import SharedOwner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.run_context_config import RunContextConfig
from tests.answers.test_answers_server import _drain, _Model, _request, _route
from tests.authed_request_factory import authenticated_user
from tests.stored_messages import load_messages, save_messages

_MOUNT = "board"
_SENTINEL = "shared:board"
_READ_ONLY = {"annotations": {"readOnlyHint": True}}


class _Gate:
    """Admits the readers in ``admitted`` to subject ``"42"``, telling each a private label."""

    def __init__(self, admitted: tuple[int, ...] = (1, 2)) -> None:
        self.admitted = admitted

    def __call__(self, request: HttpRequest, subject_id: str) -> AnswerSubject | None:
        if subject_id != "42" or request.user.pk not in self.admitted:
            return None
        return AnswerSubject(f"private {request.user.pk}", "reader", f"secret {request.user.pk}")


class _Public:
    """What every reader may be told about subject ``"42"``."""

    def __init__(self, *, id: str | None = "event:42") -> None:
        self.version = "v1"
        self.id = id

    def __call__(self, subject_id: str) -> AnswerSubject | None:
        if subject_id != "42":
            return None
        return AnswerSubject("Public 42", self.version, "the agenda", id=self.id)


class _Audit:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)

    def shared(self) -> list[dict[str, Any]]:
        return [
            json.loads(e.arguments_repr) for e in self.events if e.tool_name == "answers.shared_run"
        ]


def _skill(**kwargs: Any) -> AnswerSkill:
    kwargs.setdefault("subject", _Gate())
    kwargs.setdefault("shared_subject", _Public())
    return AnswerSkill("explain", "Explain {label}.", **kwargs)


def _server(model: Any, skill: AnswerSkill | None = None, **kwargs: Any) -> AnswersServer:
    kwargs.setdefault("config", build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300))
    kwargs.setdefault("conversation_store", DefaultConversationStore())
    kwargs.setdefault("run_store", DefaultRunStore())
    kwargs.setdefault("id", _MOUNT)
    return AnswersServer(
        ToolRegistry(),
        skills=[skill or _skill()],
        model=model if isinstance(model, FunctionModel) else model.model(),
        csrf_exempt=True,
        **kwargs,
    )


async def _get(server: AnswersServer, user: int = 1, subject: str = "42") -> Any:
    request = _request("GET", f"/answers/explain/?subject={subject}", user)
    return await _route(server, "answer")(request, skill="explain")


async def _post(server: AnswersServer, user: int = 1, **body: Any) -> Any:
    body.setdefault("subject", "42")
    request = _request("POST", "/answers/explain/", user, body)
    request.META["HTTP_COOKIE"] = "sessionid=reader-session"
    request.META["HTTP_AUTHORIZATION"] = "Bearer reader-token"
    request.COOKIES = {"sessionid": "reader-session"}
    request.session = {"reader": user}
    return await _route(server, "answer")(request, skill="explain")


async def _follow(server: AnswersServer, user: int = 1, **headers: Any) -> Any:
    request = _request("GET", "/answers/explain/events/?subject=42&after=0", user, headers=headers)
    return await _route(server, "answer_events")(request, skill="explain", follow=True)


async def _settled(server: AnswersServer, user: int = 1) -> dict[str, Any]:
    for _ in range(300):
        response = await _get(server, user)
        body = json.loads(response.content)
        if response.status_code != 200 or body["status"] != "running":
            return {"status": response.status_code, **body}
        await asyncio.sleep(0.01)
    raise AssertionError("the answer never settled")


async def _answered(server: AnswersServer, user: int = 1, **body: Any) -> dict[str, Any]:
    response = await _post(server, user, **body)
    assert isinstance(response, StreamingHttpResponse)
    await asyncio.wait_for(_drain(response), timeout=10)
    return await _settled(server, user)


def _key(version: str = "v1") -> str:
    return answer_key(
        _SENTINEL, "explain", _skill().revision_for(DEFAULT_SYSTEM_PROMPT), "event:42", version
    )


def _calling(name: str) -> FunctionModel:
    """Calls ``name`` once, then answers with what the call returned."""

    async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
        parts = [p for m in messages for p in getattr(m, "parts", [])]
        if any(p.part_kind in ("tool-return", "retry-prompt") for p in parts):
            yield "answered"
        else:
            yield {0: DeltaToolCall(name=name, json_args="{}", tool_call_id="call-1")}

    return FunctionModel(stream_function=stream_fn)


def _toolset(name: str, function: Any, metadata: Any = _READ_ONLY) -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(function, name=name, metadata=metadata)
    return toolset


def _service_user(**fields: Any) -> SimpleNamespace:
    account = {"pk": 7, "is_active": True, "is_staff": False, "is_superuser": False}
    account.update(fields)
    usable = account.pop("usable_password", False)
    return SimpleNamespace(is_authenticated=True, has_usable_password=lambda: usable, **account)


@pytest.mark.django_db(transaction=True)
async def test_b_reads_as_stored_shared_answer_with_no_run() -> None:
    model = _Model()
    server = _server(model)
    first = await _answered(server, user=1)

    read = await _get(server, user=2)
    posted = await _post(server, user=2)

    body = json.loads(read.content)
    assert (read.status_code, body["text"], body["thread_id"]) == (
        200,
        "answer 1",
        first["thread_id"],
    )
    assert body["generated_at"] is not None
    assert json.loads(posted.content)["text"] == "answer 1"
    assert len(model.calls) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_refused_reader_gets_404_on_get_post_and_events() -> None:
    model = _Model(hold=True)
    server = _server(model, _skill(subject=_Gate(admitted=(1,))))
    stream = await _post(server, user=1)
    assert isinstance(stream, StreamingHttpResponse)

    responses = [await _get(server, user=2), await _post(server, user=2), await _follow(server, 2)]

    assert [r.status_code for r in responses] == [404, 404, 404]
    model.release.set()
    await asyncio.wait_for(_drain(stream), timeout=10)
    assert len(model.calls) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_shared_subject_none_answers_404() -> None:
    server = _server(_Model(), _skill(shared_subject=lambda subject_id: None))

    assert (await _get(server)).status_code == 404


@pytest.mark.django_db(transaction=True)
async def test_a_per_reader_subject_never_reaches_the_prompt() -> None:
    model = _Model()
    server = _server(model)

    await _answered(server, user=1)

    seen = model.seen()
    assert "Public 42" in seen
    assert "the agenda" in seen
    assert "private" not in seen
    assert "secret" not in seen


@pytest.mark.django_db(transaction=True)
async def test_a_shared_subject_without_id_answers_500() -> None:
    server = _server(_Model(), _skill(shared_subject=_Public(id=None)))

    with pytest.raises(ImproperlyConfigured, match="gave no id"):
        await _get(server)


@pytest.mark.django_db(transaction=True)
async def test_a_shared_run_claims_logs_and_stores_under_the_sentinel_owner() -> None:
    server = _server(_Model())

    settled = await _answered(server, user=1)

    assert settled["thread_id"] == _key()
    conversation = await StoredConversation.objects.aget(thread_id=_key())
    claim = await StoredThreadRun.objects.aget(thread_id=_key())
    log = await StoredRunLog.objects.aget(run_id=claim.last_run_id)
    assert {conversation.owner_id, claim.owner_id, log.owner_id} == {_SENTINEL}


@pytest.mark.django_db(transaction=True)
async def test_a_changed_shared_version_is_a_new_answer_for_everyone() -> None:
    model, public = _Model(), _Public()
    server = _server(model, _skill(shared_subject=public))
    await _answered(server, user=1)

    public.version = "v2"
    settled = await _answered(server, user=2)

    assert settled["thread_id"] == _key("v2")
    assert len(model.calls) == 2


def _seer(seen: list[Any]) -> Any:
    def peek(ctx: RunContext[Any]) -> str:
        request = ctx.deps.call_context["request"]
        seen.append((ctx.deps.user, request.user, request))
        return "peeked"

    return peek


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("service", [False, True])
async def test_a_shared_runs_tool_sees_the_anonymous_or_service_user(service: bool) -> None:
    seen: list[Any] = []
    account = _service_user()
    kwargs: dict[str, Any] = {"shared_user": lambda request: account} if service else {}
    server = _server(_calling("peek"), toolsets=[_toolset("peek", _seer(seen))], **kwargs)

    await _answered(server)

    deps_user, request_user, request = seen[0]
    for user in (deps_user, request_user):
        assert user is account if service else isinstance(user, AnonymousUser)
        assert not isinstance(user, SharedOwner)
    assert not hasattr(request, "session")
    assert request.COOKIES == {}
    assert "HTTP_COOKIE" not in request.META
    assert "HTTP_AUTHORIZATION" not in request.META


class _Principals(PermissionCheck):
    def __init__(self) -> None:
        self.seen: list[Any] = []

    def has_permission(self, principal: Any, spec: Any) -> bool:
        self.seen.append(principal)
        return True


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("service", [False, True])
@pytest.mark.parametrize("route", ["mcp_server", "service_specs"])
async def test_a_shared_runs_spec_tools_act_as_the_tool_user(service: bool, route: str) -> None:
    principals = _Principals()
    reads = Parameters.of(Parameter("a", "integer", required=False))
    selector = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda **_: {"a": 1},
        reads=reads,
        permissions=[principals],
    )
    if route == "mcp_server":
        source: Any = MCPServer(name="answers")
        source.register_tool(selector, name="look", description="Look.")
    else:
        source = {"look": selector}
    account = _service_user()
    kwargs: dict[str, Any] = {"shared_user": lambda request: account} if service else {}
    server = _server(_calling("look"), **{route: source}, **kwargs)

    settled = await _answered(server)

    assert settled["degraded"] is False
    called = principals.seen[-1]
    assert called is account if service else isinstance(called, AnonymousUser)


@pytest.mark.django_db(transaction=True)
async def test_a_service_user_runs_under_its_own_sentinel() -> None:
    server = _server(_Model(), shared_user=lambda request: _service_user(pk=7))

    settled = await _answered(server)

    key = answer_key(
        "shared:board:7", "explain", _skill().revision_for(DEFAULT_SYSTEM_PROMPT), "event:42", "v1"
    )
    assert settled["thread_id"] == key


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "fields",
    [{"is_staff": True}, {"is_superuser": True}, {"usable_password": True}, {"is_active": False}],
)
async def test_a_shared_user_that_a_person_could_be_answers_500(fields: dict[str, Any]) -> None:
    server = _server(_Model(), shared_user=lambda request: _service_user(**fields))

    with pytest.raises(ImproperlyConfigured, match="shared_user must be"):
        await _get(server)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("shared", [True, False])
async def test_a_named_tool_without_read_only_hint_reaches_only_a_per_principal_run(
    shared: bool,
) -> None:
    model = _Model()
    toolset = FunctionToolset()
    toolset.add_function(lambda: "named", name="named")
    toolset.add_function(lambda: "hinted", name="hinted", metadata=_READ_ONLY)
    skill = _skill() if shared else _skill(shared_subject=None)
    server = _server(model, skill, toolsets=[toolset], read_only_tools=["named"])

    await _answered(server)

    _, info = model.calls[0]
    offered = sorted(tool.name for tool in info.function_tools)
    assert offered == (["hinted"] if shared else ["hinted", "named"])


@pytest.mark.django_db(transaction=True)
async def test_under_tool_delivery_the_context_tool_survives_a_shared_run() -> None:
    model = _Model()
    config = build_ag_ui_config(
        heartbeat_seconds=0,
        run_timeout_seconds=300,
        run_context=RunContextConfig(
            client_context=True, attachment_manifest=False, max_chars=20000, delivery="tool"
        ),
    )
    server = _server(model, config=config)

    await _answered(server)

    _, info = model.calls[0]
    assert [tool.name for tool in info.function_tools] == ["get_client_context"]


def _raises() -> str:
    raise RuntimeError("the backend is down")


def _gated_toolset() -> FunctionToolset[Any]:
    return _toolset("purge", lambda: "purged", {"annotations": {"readOnlyHint": True}})


def _failing_bridge() -> MCPServer:
    bridge = MCPServer(name="answers")
    selector = SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=lambda **_: _raises(),
        reads=Parameters.of(Parameter("a", "integer", required=False)),
        permissions=[_Principals()],
    )
    bridge.register_tool(selector, name="look", description="Look.")
    return bridge


_FAILURES = [
    pytest.param("boom", {"toolsets": [_toolset("boom", _raises)]}, id="raised"),
    pytest.param(
        "purge",
        {
            "toolsets": [_gated_toolset()],
            "config": build_ag_ui_config(
                heartbeat_seconds=0,
                run_timeout_seconds=300,
                tool_guard=ToolGuardConfig(enabled=True, require_approval=frozenset({"purge"})),
            ),
        },
        id="refused",
    ),
    pytest.param("look", {"mcp_server": _failing_bridge()}, id="error-returned"),
]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("name", "source"), _FAILURES)
async def test_a_shared_run_with_a_failed_call_is_stored_degraded(
    name: str, source: dict[str, Any]
) -> None:
    audit = _Audit()
    server = _server(_calling(name), audit_logger=audit, **source)

    settled = await _answered(server)
    again = await _get(server, user=2)

    assert (settled["status"], settled["text"], settled["degraded"]) == ("done", "answered", True)
    assert json.loads(again.content)["degraded"] is True
    assert audit.shared() == [
        {
            "skill": "explain",
            "subject_id": "event:42",
            "key": _key(),
            "reader": "1",
            "degraded": True,
            "failed_tools": [name],
        }
    ]


@pytest.mark.django_db(transaction=True)
async def test_a_degraded_answer_is_served_with_no_run() -> None:
    calls: list[Any] = []

    def peek() -> str:
        calls.append(1)
        return _raises()

    server = _server(_calling("peek"), toolsets=[_toolset("peek", peek)])
    await _answered(server)

    response = await _post(server, user=2)

    assert response.status_code == 200
    assert json.loads(response.content)["degraded"] is True
    assert len(calls) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_shared_run_with_no_failed_call_is_not_degraded() -> None:
    audit = _Audit()
    server = _server(_calling("peek"), toolsets=[_toolset("peek", _seer([]))], audit_logger=audit)

    settled = await _answered(server, user=2)

    assert settled["degraded"] is False
    assert [(a["reader"], a["degraded"], a["failed_tools"]) for a in audit.shared()] == [
        ("2", False, [])
    ]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("name", "source"), _FAILURES)
async def test_a_per_principal_run_with_a_failed_call_is_degraded_not_audited_as_shared(
    name: str, source: dict[str, Any]
) -> None:
    audit = _Audit()
    server = _server(_calling(name), _skill(shared_subject=None), audit_logger=audit, **source)

    settled = await _answered(server)
    posted = await _post(server)

    assert (settled["status"], settled["text"], settled["degraded"]) == ("done", "answered", True)
    assert (settled["can_regenerate"], json.loads(posted.content)["degraded"]) == (True, True)
    assert audit.shared() == []


@pytest.mark.django_db(transaction=True)
async def test_a_per_principal_run_with_no_failed_call_is_not_degraded() -> None:
    skill = _skill(shared_subject=None)
    server = _server(_calling("peek"), skill, toolsets=[_toolset("peek", _seer([]))])

    settled = await _answered(server)

    assert (settled["text"], settled["degraded"]) == ("answered", False)


@pytest.mark.django_db(transaction=True)
async def test_a_shared_answer_stored_before_the_record_fields_still_reads_degraded() -> None:
    server = _server(_calling("boom"), toolsets=[_toolset("boom", _raises)])
    await _answered(server)
    old = {"failed_tools": ["boom"]}
    record = {"id": "ag-ui-answers-shared-run", "role": "developer", "content": json.dumps(old)}
    await save_messages(_key(), [*(await load_messages(_key()))[:-1], record])

    body = json.loads((await _get(server, user=2)).content)

    assert (body["degraded"], body["run_id"], body["text"]) == (True, None, "answered")
    assert body["generated_at"] is not None


@pytest.mark.django_db(transaction=True)
async def test_regenerate_without_can_regenerate_is_403_and_the_answer_survives() -> None:
    model = _Model()
    server = _server(model)
    first = await _answered(server)

    refused = await _post(server, user=2, regenerate=True)
    after = await _get(server, user=2)

    assert refused.status_code == 403
    assert first["can_regenerate"] is False
    body = json.loads(after.content)
    assert (body["text"], body["can_regenerate"]) == ("answer 1", False)
    assert len(model.calls) == 1


@pytest.mark.django_db(transaction=True)
async def test_can_regenerate_decides_per_reader() -> None:
    model = _Model()
    server = _server(model, _skill(can_regenerate=lambda request: request.user.pk == 1))
    await _answered(server, user=2)

    refused = await _post(server, user=2, regenerate=True)
    rerun = await _answered(server, user=1, regenerate=True)

    assert refused.status_code == 403
    assert (rerun["text"], rerun["can_regenerate"]) == ("answer 2", True)


@pytest.mark.django_db(transaction=True)
async def test_a_per_principal_predicate_refusing_regenerate_is_403() -> None:
    server = _server(_Model(), _skill(shared_subject=None, can_regenerate=lambda request: False))
    await _answered(server)

    assert (await _post(server, regenerate=True)).status_code == 403


async def _events(response: Any) -> str:
    assert isinstance(response, StreamingHttpResponse), response.content
    return await asyncio.wait_for(_drain(response), timeout=10)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("shared", [True, False])
async def test_the_answer_events_route_replays_a_running_answer(shared: bool) -> None:
    model = _Model(hold=True)
    skill = _skill() if shared else _skill(shared_subject=None)
    server = _server(model, skill)
    stream = await _post(server, user=1)
    while not model.calls:
        await asyncio.sleep(0.01)

    follower = await _follow(server, user=1 if not shared else 2, Accept="text/event-stream")
    model.release.set()
    await _events(stream)
    replayed = await _events(follower)

    assert "answer 1" in replayed
    assert "RUN_FINISHED" in replayed


@pytest.mark.django_db(transaction=True)
async def test_the_answer_events_route_follows_a_shared_answer_on_a_get_user_mount() -> None:
    def by_header(request: HttpRequest) -> Any:
        return authenticated_user(pk=int(request.headers.get("X-Reader", "1")))

    server = _server(_Model(), get_user=by_header)
    await _answered(server, user=1)

    page = await _follow(server, user=2, **{"X-Reader": "2"})

    assert page.status_code == 200
    assert "answer 1" in page.content.decode()


@pytest.mark.django_db(transaction=True)
async def test_the_answer_events_route_is_404_with_no_run_and_get_only() -> None:
    server = _server(_Model())

    missing = await _follow(server)
    request = _request("POST", "/answers/explain/events/", 1, {"subject": "42"})
    posted = await _route(server, "answer_events")(request, skill="explain", follow=True)

    assert (missing.status_code, posted.status_code) == (404, 405)


@pytest.mark.django_db(transaction=True)
async def test_thread_events_never_serve_a_shared_key() -> None:
    server = _server(_Model(), thread_events=True)
    await _answered(server, user=1)

    responses = [
        await _route(server, "thread_events")(
            _request("GET", f"/threads/{_key()}/events/", user), thread_id=_key()
        )
        for user in (1, 2)
    ]

    assert [r.status_code for r in responses] == [404, 404]


def test_a_mount_with_a_shared_skill_needs_an_id() -> None:
    with pytest.raises(ImproperlyConfigured, match="needs id="):
        _server(_Model(), id=None)
    with pytest.raises(ImproperlyConfigured, match="may not contain ':'"):
        _server(_Model(), id="a:b")


def test_a_per_principal_mount_needs_no_id() -> None:
    _server(_Model(), _skill(shared_subject=None), id=None)


@pytest.mark.django_db(transaction=True)
async def test_the_failed_tool_record_never_reaches_a_replay() -> None:
    server = _server(_calling("boom"), toolsets=[_toolset("boom", _raises)])
    await _answered(server)

    replayed = await _events(await _follow(server, user=2, Accept="text/event-stream"))

    assert "answered" in replayed
    assert "ag-ui-answers-shared-run" not in replayed


@pytest.mark.django_db(transaction=True)
async def test_the_answer_events_url_follows_rather_than_answers() -> None:
    model = _Model(hold=True)
    server = _server(model)
    stream = await _post(server)
    while not model.calls:
        await asyncio.sleep(0.01)
    patterns, _, _ = server.urls
    match = URLResolver(RegexPattern(r"^"), patterns).resolve("answers/explain/events/")

    page = await match.func(
        _request("GET", "/answers/explain/events/?subject=42", 2), *match.args, **match.kwargs
    )

    model.release.set()
    await _events(stream)
    assert page.status_code == 200
    assert "events" in json.loads(page.content)


@pytest.mark.django_db(transaction=True)
async def test_an_errored_shared_run_is_audited_as_failed_and_stores_nothing() -> None:
    audit = _Audit()
    server = _server(_Model(fail=True), audit_logger=audit)

    response = await _post(server)
    await _events(response)

    [event] = [e for e in audit.events if e.tool_name == "answers.shared_run"]
    assert (event.success, event.error) == (False, "RuntimeError: the run stored no answer")
    assert (await _get(server)).status_code == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("acting", ["user", "subject", "agent"])
async def test_a_shared_runs_record_names_whom_its_deps_act_as(fail: bool, acting: str) -> None:
    chain = (("agent", "triage"), ("user", "1"))
    customer, agent = authenticated_user(pk=42), authenticated_user(pk=7)

    def deps(request: HttpRequest) -> AgentDeps:
        if acting == "subject":
            return AgentDeps(user=request.user, principal=Impersonating(request.user, customer))
        if acting == "agent":
            principal = ActingFor((agent, request.user))
            return AgentDeps(user=request.user, principal=principal, chain=chain)
        return AgentDeps(user=request.user)

    audit = _Audit()
    server = _server(_Model(fail=fail), audit_logger=audit, deps_factory=deps)

    await _events(await _post(server))

    [event] = [e for e in audit.events if e.tool_name == "answers.shared_run"]
    assert event.success is not fail
    assert event.chain == (chain if acting == "agent" else None)
    assert event.impersonated == (("user", "42") if acting == "subject" else None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("service", [False, True])
async def test_a_shared_runs_record_names_its_deps_user_and_clears_no_call(service: bool) -> None:
    account = _service_user()
    kwargs: dict[str, Any] = {"shared_user": lambda request: account} if service else {}
    audit = _Audit()
    server = _server(_Model(), audit_logger=audit, **kwargs)

    await _events(await _post(server))

    [event] = [e for e in audit.events if e.tool_name == "answers.shared_run"]
    assert (event.user_id, event.clearance) == (str(account.pk) if service else None, None)
    assert json.loads(event.arguments_repr)["reader"] == "1"


def _partial_then_hang() -> FunctionModel:
    async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
        yield "partial answer"
        await asyncio.sleep(30)

    return FunctionModel(stream_function=stream_fn)


@pytest.mark.django_db(transaction=True)
async def test_a_timed_out_shared_run_serves_no_partial_answer() -> None:
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=1)
    server = _server(_partial_then_hang(), config=config)

    await asyncio.wait_for(_drain(await _post(server)), timeout=10)

    assert (await _settled(server, user=2))["status"] == 404


@pytest.mark.django_db(transaction=True)
async def test_a_timed_out_per_principal_run_serves_no_partial_answer() -> None:
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=1)
    server = _server(_partial_then_hang(), _skill(shared_subject=None), config=config)

    await asyncio.wait_for(_drain(await _post(server)), timeout=10)

    assert (await _settled(server))["status"] == 404


def test_a_shared_skill_refuses_the_session_conversation_store() -> None:
    with pytest.raises(ImproperlyConfigured, match="scoped by owner"):
        _server(_Model(), conversation_store=DjangoSessionConversationStore())
    store = DjangoSessionConversationStore()
    _server(_Model(), _skill(shared_subject=None), conversation_store=store)


def test_a_shared_skill_refuses_a_host_tool_named_like_the_context_tool() -> None:
    toolset = _toolset("get_client_context", lambda: "ctx", metadata=None)
    with pytest.raises(ImproperlyConfigured, match="get_client_context"):
        _server(_Model(), toolsets=[toolset])
    _server(_Model(), toolsets=[_toolset("other", lambda: "ctx"), CombinedToolset([])])
    _server(_Model(), _skill(shared_subject=None), toolsets=[toolset])
