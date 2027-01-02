from __future__ import annotations

import json
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import AsyncRequestFactory, override_settings
from django.urls import path, reverse
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from jsonschema import Draft202012Validator
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel

from django_ag_ui import AgentsDirectory
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.connectors import ConnectorMount
from django_ag_ui.skills.skill_registry import SkillRegistry
from django_ag_ui.widgets import WidgetMount
from tests.agent.test_agui_server import _DummyTranscriptionBackend
from tests.agentapp.models import TeamAgent
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore
from tests.mentions.people import People
from tests.routineapp.models import TeamRoutine
from tests.skillapp.models import TenantSkillPolicy
from tests.widgetapp.models import Widget, WidgetPin

pytestmark = pytest.mark.django_db(transaction=True)

SCHEMA = json.loads(
    (Path(__file__).parent.parent / "fixtures/contract/capabilities.schema.json").read_text()
)
_IDLE = FunctionModel(lambda messages, info: None)


def _connectors() -> dict[str, Any]:
    return {"connectors": ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow())}


CONFIGURATIONS: list[tuple[str, dict[str, Any], list[str]]] = [
    ("bare", {}, ["tools", "mcp-apps"]),
    (
        "threads",
        {"conversation_store": DefaultConversationStore()},
        ["threads", "tools", "mcp-apps"],
    ),
    (
        "run store",
        {"run_store": DefaultRunStore()},
        ["thread-runs", "tools", "mcp-apps"],
    ),
    ("step store", {"step_store": DefaultStepStore}, ["runs", "tools", "mcp-apps"]),
    ("skills", {"skills": SkillRegistry()}, ["tools", "skills", "mcp-apps"]),
    (
        "skill editor",
        {"skill_policy": TenantSkillPolicy(), "skill_editor": True},
        ["tools", "skills", "skill-editor", "mcp-apps"],
    ),
    ("routines", {"routine_model": TeamRoutine}, ["tools", "routines", "mcp-apps"]),
    (
        "attachments",
        {"attachment_store": DefaultAttachmentStore()},
        ["tools", "attachments", "mcp-apps"],
    ),
    (
        "transcribe",
        {"transcription_backend": _DummyTranscriptionBackend()},
        ["tools", "transcribe", "mcp-apps"],
    ),
    ("connectors without the editor", "connectors", ["tools", "connectors", "mcp-apps"]),
    ("connectors with the editor", "editor", ["tools", "connectors", "mcp-apps"]),
    (
        "widgets",
        {"widgets": WidgetMount(Widget, WidgetPin), "step_store": DefaultStepStore},
        ["runs", "tools", "mcp-apps", "widgets"],
    ),
    ("mentions", {"mentions": [People().source()]}, ["tools", "mcp-apps", "mentions"]),
    ("named agents", {"named_agents": TeamAgent}, ["tools", "mcp-apps", "named-agents"]),
]


def _options(configured: Any) -> dict[str, Any]:
    if configured == "connectors":
        return _connectors()
    if configured == "editor":
        return _connectors() | {"connector_editor": True}
    return configured


def _server(server_class: type[AGUIServer] = AGUIServer, **kwargs: Any) -> AGUIServer:
    kwargs = {"id": "caps", "namespace": "caps"} | kwargs
    return server_class(
        ToolRegistry(),
        model=_IDLE if "routine_model" in kwargs else TestModel(),
        csrf_exempt=True,
        require_authenticated=False,
        **kwargs,
    )


def _view(server: AGUIServer) -> Any:
    return next(p for p in server.urls[0] if p.name == "capabilities").callback


async def _get(server: AGUIServer, method: str = "get") -> Any:
    return await _view(server)(getattr(AuthedAsyncRequestFactory(), method)("/"))


@pytest.mark.parametrize(("label", "configured", "surfaces"), CONFIGURATIONS)
async def test_surfaces_name_exactly_the_routes_the_mount_serves(
    label: str, configured: Any, surfaces: list[str]
) -> None:
    server = _server(**_options(configured))

    body = json.loads((await _get(server)).content)

    assert body["surfaces"] == surfaces, label
    Draft202012Validator(SCHEMA).validate(body)


async def test_the_body_is_the_mounts_agent_capabilities_with_the_contract_keys() -> None:
    server = _server(name="Board", conversation_store=DefaultConversationStore())

    response = await _get(server)
    body = json.loads(response.content)

    declared = server.agent_capabilities().model_dump(mode="json", by_alias=True, exclude_none=True)
    assert response.status_code == 200
    assert body == declared | {
        "contractVersion": 1,
        "surfaces": ["threads", "tools", "mcp-apps"],
        "maxContextChars": 20000,
    }
    assert body["identity"] == {"name": "Board"}


async def test_a_subclass_declaration_is_served_as_it_overrides() -> None:
    class Custom(AGUIServer):
        def agent_capabilities(self) -> Any:
            return super().agent_capabilities().model_copy(update={"custom": {"x": 1}})

    server = Custom(
        ToolRegistry(), model=TestModel(), csrf_exempt=True, require_authenticated=False
    )

    body = json.loads((await _get(server)).content)

    assert body["custom"] == {"x": 1}


async def test_a_post_is_a_405_on_an_open_mount() -> None:
    assert (await _get(_server(), "post")).status_code == 405


async def test_an_anonymous_post_on_a_closed_mount_is_a_401_not_a_405() -> None:
    closed = AGUIServer(ToolRegistry(), model=TestModel(), csrf_exempt=True)
    anonymous = AsyncRequestFactory().post("/")
    anonymous.user = AnonymousUser()

    assert (await _view(closed)(anonymous)).status_code == 401


async def test_the_mounts_authorize_predicate_gates_the_document() -> None:
    staff = _server(authorize=lambda request: False)

    assert (await _get(staff)).status_code == 403


async def test_the_mounts_get_user_hook_admits_the_caller() -> None:
    hooked = AGUIServer(
        ToolRegistry(),
        model=TestModel(),
        csrf_exempt=True,
        get_user=lambda request: SimpleNamespace(is_authenticated=True, pk=1),
    )

    assert (await _view(hooked)(AsyncRequestFactory().get("/"))).status_code == 200


async def test_the_contract_keys_win_over_a_subclass_declaring_the_same_names() -> None:
    class Claiming(AGUIServer):
        def agent_capabilities(self) -> Any:
            return (
                super()
                .agent_capabilities()
                .model_copy(update={"surfaces": ["bogus"], "contractVersion": 99})
            )

    server = Claiming(
        ToolRegistry(), model=TestModel(), csrf_exempt=True, require_authenticated=False
    )

    body = json.loads((await _get(server)).content)

    assert (body["contractVersion"], body["surfaces"]) == (1, ["tools", "mcp-apps"])


class _ClaimingACap(AGUIServer):
    def agent_capabilities(self) -> Any:
        return super().agent_capabilities().model_copy(update={"maxContextChars": 7})


@pytest.mark.parametrize("server_class", [AGUIServer, _ClaimingACap])
@pytest.mark.parametrize(
    ("run_context", "expected"),
    [
        ({}, 20000),
        ({"MAX_CHARS": 5000}, 5000),
        ({"MAX_CHARS": 1}, 1),
        ({"ATTACHMENT_MANIFEST": False}, 20000),
        ({"DELIVERY": "tool"}, 20000),
    ],
)
async def test_the_document_states_the_mounts_client_context_cap(
    server_class: type[AGUIServer], run_context: dict[str, Any], expected: int
) -> None:
    with override_settings(DJANGO_AG_UI={"RUN_CONTEXT": run_context}):
        server = _server(server_class)

    body = json.loads((await _get(server)).content)

    assert body["maxContextChars"] == expected
    Draft202012Validator(SCHEMA).validate(body)


@pytest.mark.parametrize("server_class", [AGUIServer, _ClaimingACap])
@pytest.mark.parametrize(
    "run_context",
    [{"CLIENT_CONTEXT": False}, {"MAX_CHARS": 0}, {"MAX_CHARS": -1}],
    ids=["client context off", "zero", "negative"],
)
async def test_a_mount_that_shows_no_client_context_states_no_cap(
    server_class: type[AGUIServer], run_context: dict[str, Any]
) -> None:
    with override_settings(DJANGO_AG_UI={"RUN_CONTEXT": run_context}):
        server = _server(server_class)

    body = json.loads((await _get(server)).content)

    assert "maxContextChars" not in body
    Draft202012Validator(SCHEMA).validate(body)


async def test_the_contract_schema_refuses_a_cap_below_one() -> None:
    body = {"contractVersion": 1, "surfaces": []}

    assert Draft202012Validator(SCHEMA).is_valid(body | {"maxContextChars": 1})
    assert not Draft202012Validator(SCHEMA).is_valid(body | {"maxContextChars": 0})


async def test_the_directory_entry_carries_the_capabilities_and_connectors_urls() -> None:
    plain = _server(id="plain", namespace="plain")
    edited = _server(id="edited", namespace="edited", **_options("editor"))
    members = _server(id="members", namespace="members", **_options("connectors"))
    directory = AgentsDirectory([plain, edited, members], namespace="cap_dir")
    urlconf = ModuleType("cap_dir_urls")
    urlconf.urlpatterns = [
        path("plain/", plain.urls),
        path("edited/", edited.urls),
        path("members/", members.urls),
        path("home/", directory.urls),
    ]
    agents = next(p for p in directory.urls[0] if p.name == "agents").callback

    with override_settings(ROOT_URLCONF=urlconf):
        response = await agents(AuthedAsyncRequestFactory().get("/"))
        first, second, third = json.loads(response.content)["agents"]
        expected = (reverse("edited:capabilities"), reverse("edited:connectors"))

    assert (first["capabilities_url"], first["connectors_url"]) == ("/plain/capabilities/", None)
    assert (second["capabilities_url"], second["connectors_url"]) == expected
    assert third["connectors_url"] == "/members/connectors/"
