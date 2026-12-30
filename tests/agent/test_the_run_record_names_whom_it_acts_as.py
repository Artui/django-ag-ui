from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest
from django.test import AsyncRequestFactory
from django_service_specs import Impersonating, ServiceSpec, Unrestricted
from django_spec_agents import AgentDeps, AuditEvent
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_mcp import MCPServer
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer, ToolRegistry
from django_ag_ui.agent import run_owner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.team_mount import TeamMount
from tests.agent.test_agui_view import _blocking_model, _cancel_mid_stream, _run_input
from tests.agent.test_mcp_apps_route import _call
from tests.agent.test_mcp_apps_route import _post as _post_app_call
from tests.agentapp.team import named_agent, person
from tests.authed_request_factory import AuthedRequestFactory, authenticated_user

pytestmark = pytest.mark.django_db(transaction=True)

_CUSTOMER = authenticated_user(pk=42, username="customer")
_KEY = UUID("6f1c2a3e-9b0d-4c51-8a57-2f4e6d7c8b90")
_ENDINGS = {
    "fails": "run failed: ",
    "is stopped": "cancelled: run stopped",
    "times out": "cancelled: run timed out",
}
endings = pytest.mark.parametrize("ending", _ENDINGS)


@pytest.fixture(autouse=True)
def _notice_a_cancel_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_owner, "_WATCH_SECONDS", 0.01)


class _Audit:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)

    def run(self) -> AuditEvent:
        (event,) = [e for e in self.events if e.tool_name == "agent.run"]
        return event


def _as_the_customer(request: HttpRequest) -> AgentDeps:
    """Deps of a run logged in as the customer, with the request's user behind it."""
    return AgentDeps(user=request.user, principal=Impersonating(request.user, _CUSTOMER))


async def _cut_off(ending: str, user: Any, prepare: Any = None, **options: Any) -> AuditEvent:
    """The run record of a turn on a ``TeamMount`` that ends as ``ending`` says."""
    audit = _Audit()

    async def stream(messages: list[Any], info: AgentInfo) -> AsyncIterator[str]:
        yield "partial"
        if ending == "fails":
            raise RuntimeError("kaboom")
        if ending == "is stopped":
            request = mount.server.headless_request(user)
            assert await mount.server.request_cancel("t1", request=request)
        await asyncio.Event().wait()

    timeout = 1 if ending == "times out" else 60
    mount = TeamMount(
        model=FunctionModel(stream_function=stream),
        audit_logger=audit,
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=timeout),
        **options,
    )
    if prepare is not None:
        await prepare(mount)
    async with asyncio.timeout(20):
        await mount.turn(user, "t1")
    event = audit.run()
    assert (event.error or "").startswith(_ENDINGS[ending])
    return event


@endings
async def test_the_record_of_an_impersonated_run_names_the_subject(ending: str) -> None:
    event = await _cut_off(ending, authenticated_user(), deps_factory=_as_the_customer)

    assert (event.impersonated, event.chain) == (("user", "42"), None)
    assert (event.user_id, event.clearance) == ("1", None)


@endings
async def test_the_record_of_a_named_agents_run_carries_its_chain(ending: str) -> None:
    ana = await sync_to_async(person)("ana")
    await sync_to_async(named_agent)("triage", ana)

    async def acting(mount: TeamMount) -> None:
        await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk))

    event = await _cut_off(ending, ana, acting)

    assert event.chain == (("agent", "triage"), ("user", str(ana.pk)))
    assert event.impersonated is None
    assert (event.user_id, event.clearance) == (str(ana.pk), None)


async def test_a_run_refused_before_its_chain_was_looked_up_records_none() -> None:
    ana, audit = await sync_to_async(person)("ana"), _Audit()
    await sync_to_async(named_agent)("triage", ana, enabled=False)
    mount = TeamMount(audit_logger=audit)
    await mount.keep(ana, "t1", ("agent", "triage"), ("user", ana.pk))

    await mount.turn(ana, "t1")

    assert (audit.run().error or "").startswith("run failed: ")
    assert (mount.ran, audit.run().chain) == ([], None)


@endings
async def test_the_record_of_a_run_as_its_user_names_nobody_else(ending: str) -> None:
    event = await _cut_off(ending, authenticated_user())

    assert (event.chain, event.impersonated) == (None, None)
    assert (event.user_id, event.clearance) == ("1", None)


@pytest.mark.parametrize(
    ("deps_factory", "impersonated"), [(_as_the_customer, ("user", "42")), (None, None)]
)
async def test_the_record_of_a_run_its_client_left_names_the_subject(
    deps_factory: Callable[[HttpRequest], AgentDeps] | None, impersonated: Any
) -> None:
    audit, closed = _Audit(), asyncio.Event()
    server = AGUIServer(
        ToolRegistry(),
        model=_blocking_model(closed),
        csrf_exempt=True,
        audit_logger=audit,
        conversation_store=NullConversationStore(),
        deps_factory=deps_factory,
    )
    view = next(route for route in server.urls[0] if route.name == "endpoint").callback
    request = AuthedRequestFactory().post("/", _run_input("hi"), content_type="application/json")

    await _cancel_mid_stream(await view(request), "answer")

    event = audit.run()
    assert (event.error or "").startswith("cancelled: client disconnected")
    assert (event.chain, event.impersonated) == (None, impersonated)
    assert (event.user_id, event.clearance) == ("1", None)


@pytest.mark.parametrize(
    ("user", "user_id"),
    [(AnonymousUser(), None), (authenticated_user(pk=_KEY), str(_KEY))],
    ids=["anonymous", "uuid key"],
)
async def test_the_record_of_a_run_its_client_left_names_its_user(
    user: Any, user_id: str | None
) -> None:
    audit, closed = _Audit(), asyncio.Event()
    server = AGUIServer(
        ToolRegistry(),
        model=_blocking_model(closed),
        csrf_exempt=True,
        require_authenticated=False,
        audit_logger=audit,
        conversation_store=NullConversationStore(),
    )
    view = next(route for route in server.urls[0] if route.name == "endpoint").callback
    request = AsyncRequestFactory().post("/", _run_input("hi"), content_type="application/json")
    request.user = user

    await _cancel_mid_stream(await view(request), "answer")

    event = audit.run()
    assert (event.error or "").startswith("cancelled: client disconnected")
    assert (event.user_id, event.clearance) == (user_id, None)


async def test_a_views_own_call_on_an_impersonating_mount_acts_as_the_requests_user() -> None:
    audit, built, acted = _Audit(), [], []

    def whoami(user: Any) -> dict[str, Any]:
        acted.append(user)
        return {"user": user.pk}

    apps = MCPServer(name="apps")
    spec = ServiceSpec(service=whoami, atomic=False, permissions=[Unrestricted()])
    apps.register_tool(spec, name="whoami", description="Say who is asking.")

    def deps_factory(request: HttpRequest) -> AgentDeps:
        built.append(request)
        return _as_the_customer(request)

    server = AGUIServer(
        ToolRegistry(),
        model=TestModel(),
        csrf_exempt=True,
        audit_logger=audit,
        deps_factory=deps_factory,
        mcp_server=apps,
    )
    view = next(route for route in server.urls[0] if route.name == "mcp_apps").callback

    response = await view(_post_app_call(_call("mcp", "whoami", {})))

    assert "error" not in json.loads(response.content)
    assert (acted, built) == ([authenticated_user()], [])
    (event,) = audit.events
    assert event.tool_name == "mcp_apps.tools/call"
    assert (event.chain, event.impersonated) == (None, None)
