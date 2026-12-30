from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorUrlRefusedError,
    CredentialHolder,
    TokenPair,
    snapshot_tool,
)
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.connectors import ConnectorEditorView, ConnectorMount
from django_ag_ui.connectors.utils import list_server_tools
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import BrokenStore, FakeFlow, MemoryStore, connector
from tests.raise_quoting_a_key import KEY, RAISED
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)

_SEARCH = ToolDefinition(
    name="search", description="Find.", parameters_json_schema={"type": "object"}
)
_SEND = ToolDefinition(name="send", description="Send.", parameters_json_schema={"type": "object"})


class _SignedIn(MemoryStore):
    """Holds a token for whoever asks, as after a sign-in."""

    async def get(self, connector: Any, user: Any) -> str:
        return "token"


def _call(
    user: Any,
    method: str = "get",
    body: Any = None,
    connector_id: str | None = None,
    action: str | None = None,
    store: MemoryStore | None = None,
) -> Any:
    mount = ConnectorMount(TenantConnectorPolicy(), store or MemoryStore(), FakeFlow())
    view = ConnectorEditorView(mount, csrf_exempt=False)
    return async_to_sync(view)(request_as(user, method, body), connector_id, action)


def _listing(response: Any) -> Any:
    return json.loads(response.content)


def test_the_list_serves_only_what_can_write_admits() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Ann Notes", ann, enabled=False)
    connector(acme, "Team Docs")
    connector(Tenant.objects.create(name="other"), "Elsewhere")
    store = MemoryStore()
    store.held[(mine.pk, ann.pk)] = "secret-token"
    response = _call(ann, store=store)
    assert _listing(response) == {
        "connectors": [
            {
                "id": str(mine.pk),
                "name": "Ann Notes",
                "url": "https://ann-notes.example/mcp",
                "host": "ann-notes.example",
                "enabled": False,
                "sharedCredential": False,
                "authorized": True,
                "allowedTools": [],
                "approvedTools": [],
                "alwaysAllowedTools": [],
            }
        ]
    }
    assert b"secret-token" not in response.content


def test_an_editors_list_reads_the_shared_credential() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    shared = connector(acme, "Ann Team", ann, shared_credential=True)
    store = MemoryStore()
    store.held[(shared.pk, None)] = "team-key"
    rows = _listing(_call(ann, store=store))["connectors"]
    assert [(row["id"], row["authorized"]) for row in rows] == [(str(shared.pk), True)]


def test_an_admin_lists_the_team_connectors_too() -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    connector(acme, "Team Docs")
    names = [entry["name"] for entry in _listing(_call(boss))["connectors"]]
    assert names == ["Team Docs"]


def test_create_writes_in_the_policy_scope_and_answers_201() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    response = _call(ann, "post", {"name": " Linear ", "url": "https://mcp.linear.example/mcp"})
    assert response.status_code == 201
    created = TenantConnector.objects.get()
    assert (created.name, created.owner, created.tenant) == ("Linear", ann, acme)
    assert created.allowed_tools is None
    assert _listing(response)["id"] == str(created.pk)


def test_create_refuses_a_url_the_url_policy_refuses() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    response = _call(ann, "post", {"name": "Inside", "url": "https://inside.example/mcp"})
    assert response.status_code == 400
    assert _listing(response)["field"] == "url"
    assert not TenantConnector.objects.exists()


def test_create_refuses_a_missing_name() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    response = _call(ann, "post", {"name": " ", "url": "https://a.example/mcp"})
    assert (response.status_code, _listing(response)["field"]) == (400, "name")


class _NoWrites(TenantConnectorPolicy):
    def can_write(self, request: Any, connector: Any) -> bool:
        return False


def test_create_is_403_when_can_write_refuses_the_new_connector() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    view = ConnectorEditorView(ConnectorMount(_NoWrites(), MemoryStore(), FakeFlow()))
    body = {"name": "Linear", "url": "https://mcp.linear.example/mcp"}
    response = async_to_sync(view)(request_as(ann, "post", body))
    assert response.status_code == 403


_VIEWED = ToolDefinition(
    name="search",
    description="Find.",
    parameters_json_schema={"type": "object"},
    metadata={"meta": {"ui": {"resourceUri": "ui://linear/search"}}},
)


def _reviewed(tool: ToolDefinition, *, allowed: bool = True, always: bool = False) -> Any:
    hashed = snapshot_tool(tool).schema_hash
    return {"name": tool.name, "schemaHash": hashed, "allowed": allowed, "alwaysAllowed": always}


def _echoed(tool: ToolDefinition, **changes: Any) -> Any:
    return {**_reviewed(tool), "viewUri": snapshot_tool(tool).view_uri, **changes}


def test_update_records_the_reviewed_tools_and_keeps_the_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_SEARCH, _SEND])
    tools = [_reviewed(_SEARCH, always=True), _reviewed(_SEND, allowed=False)]
    body = {"name": "Linear 2", "tools": tools}
    response = _call(ann, "put", body, str(mine.pk), store=_SignedIn())
    assert response.status_code == 200
    mine.refresh_from_db()
    assert mine.name == "Linear 2"
    assert mine.get_approved_tools() == (snapshot_tool(_SEARCH), snapshot_tool(_SEND))
    assert (mine.allowed_tools, mine.always_allowed_tools) == (["search"], ["search"])


def _views(found: Any) -> list[tuple[str, str | None]]:
    """`ApprovedTool.view_uri` is `compare=False`, so views are asserted on their own."""
    return [(tool.name, tool.view_uri) for tool in found.get_approved_tools()]


def _never_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(connector: Any, credential: Any, **_: Any) -> list[ToolDefinition]:
        raise AssertionError("a PUT without viewUri or a new yes must not list the server")

    monkeypatch.setattr("django_ag_ui.connectors.connector_editor_view.list_server_tools", refuse)


def test_a_save_without_view_uri_lists_nothing_and_keeps_the_held_view_of_an_unchanged_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    mine.set_approved_tools([snapshot_tool(_VIEWED), snapshot_tool(_SEND)])
    mine.save()
    _never_listed(monkeypatch)
    tools = [_reviewed(_VIEWED), _reviewed(_SEND)]
    assert _call(ann, "put", {"name": "Linear", "tools": tools}, str(mine.pk)).status_code == 200
    mine.refresh_from_db()
    assert mine.get_approved_tools() == (snapshot_tool(_VIEWED), snapshot_tool(_SEND))
    assert _views(mine) == [("search", "ui://linear/search"), ("send", None)]


def test_a_save_without_view_uri_drops_the_held_view_when_the_hash_differs() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    mine.set_approved_tools([snapshot_tool(_VIEWED)])
    mine.save()
    tool = {**_reviewed(_VIEWED), "schemaHash": "another"}
    assert _call(ann, "put", {"name": "Linear", "tools": [tool]}, str(mine.pk)).status_code == 200
    mine.refresh_from_db()
    assert mine.get_approved_tools() == (ApprovedTool("search", "another", None),)
    assert _views(mine) == [("search", None)]


def test_a_save_without_view_uri_gives_a_new_tool_no_view_and_never_the_clients() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    held = snapshot_tool(_SEND).schema_hash
    mine.set_approved_tools([ApprovedTool("send", held, "ui://held/send")])
    mine.save()
    tools = [_reviewed(_VIEWED), _reviewed(_SEND)]
    assert _call(ann, "put", {"name": "Linear", "tools": tools}, str(mine.pk)).status_code == 200
    mine.refresh_from_db()
    assert _views(mine) == [("search", None), ("send", "ui://held/send")]


def test_one_tool_echoing_view_uri_lists_the_server_and_a_tool_without_it_keeps_its_held_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    mine.set_approved_tools([ApprovedTool("send", "sent", "ui://held/send")])
    mine.save()
    _serving(monkeypatch, [_VIEWED, _SEND])
    tools = [_echoed(_VIEWED), {**_reviewed(_SEND), "schemaHash": "sent"}]
    assert (
        _call(
            ann, "put", {"name": "Linear", "tools": tools}, str(mine.pk), store=_SignedIn()
        ).status_code
        == 200
    )
    mine.refresh_from_db()
    assert mine.get_approved_tools() == (
        snapshot_tool(_VIEWED),
        ApprovedTool("send", "sent", "ui://held/send"),
    )
    assert _views(mine) == [("search", "ui://linear/search"), ("send", "ui://held/send")]


@pytest.mark.parametrize("tool", [_VIEWED, _SEARCH])
def test_an_echo_equal_to_the_live_view_stores_the_live_view(
    monkeypatch: pytest.MonkeyPatch, tool: ToolDefinition
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [tool])
    response = _call(
        ann, "put", {"name": "Linear", "tools": [_echoed(tool)]}, str(mine.pk), store=_SignedIn()
    )
    assert response.status_code == 200
    mine.refresh_from_db()
    assert mine.get_approved_tools() == (snapshot_tool(tool),)
    assert mine.get_approved_tools()[0].view_uri == snapshot_tool(tool).view_uri


@pytest.mark.parametrize("echo", ["ui://evil/view", None])
def test_an_echo_that_differs_from_the_live_view_is_409_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, echo: str | None
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_VIEWED])
    tools = [_echoed(_VIEWED, viewUri=echo)]
    response = _call(
        ann, "put", {"name": "Linear 2", "tools": tools}, str(mine.pk), store=_SignedIn()
    )
    assert (response.status_code, _listing(response)["field"]) == (409, "tools")
    assert "changed on the server since it was reviewed" in _listing(response)["error"]
    mine.refresh_from_db()
    assert (mine.name, mine.get_approved_tools()) == ("Linear", ())


def test_an_echo_of_a_view_the_server_dropped_is_409(monkeypatch: pytest.MonkeyPatch) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_SEARCH])
    tools = [_echoed(_SEARCH, viewUri="ui://linear/search")]
    response = _call(
        ann, "put", {"name": "Linear", "tools": tools}, str(mine.pk), store=_SignedIn()
    )
    assert response.status_code == 409


def test_an_echoed_tool_the_server_no_longer_lists_is_409_with_its_own_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_SEND])
    tools = [_echoed(_SEARCH)]
    response = _call(
        ann, "put", {"name": "Linear 2", "tools": tools}, str(mine.pk), store=_SignedIn()
    )
    assert (response.status_code, _listing(response)["field"]) == (409, "tools")
    assert _listing(response)["error"] == "search is no longer listed by the server: test again."
    mine.refresh_from_db()
    assert (mine.name, mine.get_approved_tools()) == ("Linear", ())


def test_an_echo_with_a_stale_hash_is_409_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_SEARCH])
    tools = [_echoed(_SEARCH, schemaHash="stale")]
    response = _call(
        ann, "put", {"name": "Linear 2", "tools": tools}, str(mine.pk), store=_SignedIn()
    )
    assert (response.status_code, _listing(response)["field"]) == (409, "tools")
    assert "changed on the server since it was reviewed" in _listing(response)["error"]
    mine.refresh_from_db()
    assert (mine.name, mine.get_approved_tools()) == ("Linear", ())


def test_a_failing_echoed_tool_saves_the_others_not_either(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_SEARCH, _SEND])
    tools = [_reviewed(_SEND), _echoed(_SEARCH, schemaHash="stale")]
    response = _call(
        ann, "put", {"name": "Linear 2", "tools": tools}, str(mine.pk), store=_SignedIn()
    )
    assert response.status_code == 409
    mine.refresh_from_db()
    assert (mine.name, mine.get_approved_tools()) == ("Linear", ())


def test_an_approval_the_server_cannot_list_for_is_502(monkeypatch: pytest.MonkeyPatch) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)

    async def broken(connector: Any, credential: Any, **_: Any) -> list[ToolDefinition]:
        raise OSError("internal detail")

    monkeypatch.setattr("django_ag_ui.connectors.connector_editor_view.list_server_tools", broken)
    body = {"name": "Linear", "tools": [_echoed(_SEARCH)]}
    response = _call(ann, "put", body, str(mine.pk), store=_SignedIn())
    assert response.status_code == 502
    assert _listing(response) == {
        "error": "The server did not list its tools.",
        "status": "unreachable",
    }


def test_the_test_shows_each_view_and_whether_it_changed_since_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    mine.set_approved_tools([snapshot_tool(_SEARCH), snapshot_tool(_SEND)])
    mine.save()
    _serving(monkeypatch, [_VIEWED, _SEND])
    body = _listing(_call(ann, "post", {}, str(mine.pk), "test", store=_SignedIn()))
    views = {t["name"]: (t["status"], t["viewUri"], t["viewChanged"]) for t in body["tools"]}
    assert views == {
        "search": ("approved", "ui://linear/search", True),
        "send": ("approved", None, False),
    }
    reworded = ToolDefinition(name="search", description="Find more.", metadata=_VIEWED.metadata)
    hashed = snapshot_tool(_SEND).schema_hash
    mine.set_approved_tools([snapshot_tool(_SEARCH), ApprovedTool("send", hashed, "ui://old")])
    mine.save()
    _serving(monkeypatch, [reworded, _SEND])
    body = _listing(_call(ann, "post", {}, str(mine.pk), "test", store=_SignedIn()))
    assert [(t["status"], t["viewChanged"]) for t in body["tools"]] == [
        ("changed", False),
        ("approved", False),
    ]
    mine.set_approved_tools([snapshot_tool(_VIEWED)])
    mine.save()
    _serving(monkeypatch, [_VIEWED, _SEND])
    body = _listing(_call(ann, "post", {}, str(mine.pk), "test", store=_SignedIn()))
    assert [(t["status"], t["viewChanged"]) for t in body["tools"]] == [
        ("approved", False),
        ("new", False),
    ]


def test_update_refuses_a_new_url() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    body = {"name": "Linear", "url": "https://evil.example/mcp", "tools": []}
    response = _call(ann, "put", body, str(mine.pk))
    assert (response.status_code, _listing(response)["field"]) == (400, "url")
    mine.refresh_from_db()
    assert mine.url == "https://linear.example/mcp"


def test_create_takes_a_shared_credential() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    body = {"name": "Linear", "url": "https://mcp.linear.example/mcp", "sharedCredential": True}
    response = _call(ann, "post", body)
    assert response.status_code == 201
    assert _listing(response)["sharedCredential"] is True
    assert TenantConnector.objects.get().shared_credential is True


def test_create_refuses_a_shared_credential_that_is_not_a_boolean() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    body = {"name": "Linear", "url": "https://mcp.linear.example/mcp", "sharedCredential": 1}
    response = _call(ann, "post", body)
    assert (response.status_code, _listing(response)["field"]) == (400, "sharedCredential")
    assert not TenantConnector.objects.exists()


class _NoSharedKeys(TenantConnectorPolicy):
    def can_write(self, request: Any, connector: Any) -> bool:
        return not connector.shared_credential and super().can_write(request, connector)


def test_can_write_sees_the_shared_credential_on_the_unsaved_connector() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    view = ConnectorEditorView(ConnectorMount(_NoSharedKeys(), MemoryStore(), FakeFlow()))
    body = {"name": "Linear", "url": "https://mcp.linear.example/mcp", "sharedCredential": True}
    response = async_to_sync(view)(request_as(ann, "post", body))
    assert response.status_code == 403
    assert not TenantConnector.objects.exists()


@pytest.mark.parametrize("shared", [True, False])
def test_update_refuses_a_change_of_shared_credential(shared: bool) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann, shared_credential=shared)
    body = {"name": "Linear", "sharedCredential": not shared, "tools": []}
    response = _call(ann, "put", body, str(mine.pk))
    assert (response.status_code, _listing(response)["field"]) == (400, "sharedCredential")
    mine.refresh_from_db()
    assert mine.shared_credential is shared
    same = {"name": "Linear", "sharedCredential": shared, "tools": []}
    assert _call(ann, "put", same, str(mine.pk)).status_code == 200


def test_update_accepts_the_same_url() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    body = {"name": "Linear", "url": mine.url, "tools": []}
    assert _call(ann, "put", body, str(mine.pk)).status_code == 200


def test_always_allow_is_403_where_the_policy_refuses_it() -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    team = connector(acme, "Team Docs")
    tools = [{"name": "search", "schemaHash": "h", "allowed": True, "alwaysAllowed": True}]
    response = _call(boss, "put", {"name": "Team Docs", "tools": tools}, str(team.pk))
    assert (response.status_code, _listing(response)["field"]) == (403, "tools")
    team.refresh_from_db()
    assert team.always_allowed_tools == []


@pytest.mark.parametrize(
    "tools",
    [
        None,
        ["search"],
        [{"schemaHash": "h", "allowed": True, "alwaysAllowed": False}],
        [{"name": "s", "allowed": True, "alwaysAllowed": False}],
        [{"name": "s", "schemaHash": "h", "alwaysAllowed": False}],
        [{"name": "s", "schemaHash": "h", "allowed": True}],
        [{"name": "s", "schemaHash": "h", "allowed": True, "alwaysAllowed": False, "viewUri": 5}],
        [{"name": "s", "schemaHash": "h", "allowed": True, "alwaysAllowed": False, "appOnly": 1}],
        [{"name": "s", "schemaHash": "h", "allowed": True, "alwaysAllowed": True, "appOnly": True}],
        [
            {
                "name": "s",
                "schemaHash": "h",
                "allowed": True,
                "alwaysAllowed": True,
                "newAlwaysAllow": 1,
            }
        ],
        [
            {
                "name": "s",
                "schemaHash": "h",
                "allowed": True,
                "alwaysAllowed": False,
                "newAlwaysAllow": True,
            }
        ],
    ],
)
def test_malformed_tools_are_400(tools: Any) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    response = _call(ann, "put", {"name": "Linear", "tools": tools}, str(mine.pk))
    assert (response.status_code, _listing(response)["field"]) == (400, "tools")


def test_patch_turns_it_off_and_on() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    assert _listing(_call(ann, "patch", {"enabled": False}, str(mine.pk)))["enabled"] is False
    mine.refresh_from_db()
    assert mine.enabled is False
    assert _listing(_call(ann, "patch", {"enabled": True}, str(mine.pk)))["enabled"] is True


def test_patch_needs_a_boolean() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    response = _call(ann, "patch", {"enabled": "no"}, str(mine.pk))
    assert (response.status_code, _listing(response)["field"]) == (400, "enabled")


def test_delete_revokes_every_credential_and_removes_it() -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    ann = member("ann", acme)
    team = connector(acme, "Team Docs")
    kept = connector(acme, "Kept")
    store = MemoryStore()
    store.held = {(team.pk, boss.pk): "b", (team.pk, ann.pk): "a", (team.pk, None): "shared"}
    store.held[(kept.pk, ann.pk)] = "k"
    response = _call(boss, "delete", connector_id=str(team.pk), store=store)
    assert response.status_code == 204
    assert sorted(store.revoked, key=str) == sorted(
        [(team.pk, boss.pk), (team.pk, ann.pk), (team.pk, None)], key=str
    )
    assert store.held == {(kept.pk, ann.pk): "k"}
    assert list(TenantConnector.objects.values_list("name", flat=True)) == ["Kept"]


def test_a_connector_the_caller_cannot_write_is_404() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    team = connector(acme, "Team Docs")
    response = _call(ann, "delete", connector_id=str(team.pk))
    assert response.status_code == 404
    assert TenantConnector.objects.filter(pk=team.pk).exists()


def test_a_write_must_be_json() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    view = ConnectorEditorView(ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow()))
    request = request_as(ann, "post")
    request.META["CONTENT_TYPE"] = "text/plain"
    assert async_to_sync(view)(request).status_code == 415


def test_a_body_that_is_not_an_object_is_400() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    assert _call(ann, "post", ["a list"]).status_code == 400


def test_an_anonymous_caller_is_401() -> None:
    assert _call(AnonymousUser()).status_code == 401


@pytest.mark.parametrize(
    ("method", "connector_id", "action"),
    [("put", None, None), ("get", "1", None), ("get", "1", "test")],
)
def test_other_methods_are_405(method: str, connector_id: str | None, action: str | None) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    body = None if method == "get" else {}
    assert _call(ann, method, body, connector_id, action).status_code == 405


def test_csrf_is_checked_unless_explicitly_exempted() -> None:
    mount = ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow())
    assert ConnectorEditorView(mount).csrf_exempt is False
    assert ConnectorEditorView(mount, csrf_exempt=True).csrf_exempt is True


def _serving(monkeypatch: pytest.MonkeyPatch, tools: list[ToolDefinition]) -> list[Any]:
    seen: list[Any] = []

    async def listed(connector: Any, credential: Any, **_: Any) -> list[ToolDefinition]:
        seen.append(credential)
        return tools

    monkeypatch.setattr("django_ag_ui.connectors.connector_editor_view.list_server_tools", listed)
    return seen


def test_the_test_lists_tools_against_the_snapshot_and_turns_none_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    changed = ToolDefinition(name="send", description="Send now.", parameters_json_schema={})
    mine = connector(acme, "Linear", ann, allowed_tools=["search"])
    mine.set_approved_tools(
        [snapshot_tool(_SEARCH), snapshot_tool(_SEND), ApprovedTool("gone", "h")]
    )
    mine.save()
    seen = _serving(monkeypatch, [_SEARCH, changed, ToolDefinition(name="fresh")])
    store = MemoryStore()
    store.held[(mine.pk, ann.pk)] = "ann-token"
    body = _listing(_call(ann, "post", {}, str(mine.pk), "test", store=store))
    assert seen == ["ann-token"]
    statuses = {tool["name"]: (tool["status"], tool["allowed"]) for tool in body["tools"]}
    assert statuses == {
        "search": ("approved", True),
        "send": ("changed", False),
        "fresh": ("new", False),
    }
    assert body["tools"][0]["schemaHash"] == snapshot_tool(_SEARCH).schema_hash
    assert body["tools"][0]["canAlwaysAllow"] is True
    assert body["removed"] == ["gone"]
    mine.refresh_from_db()
    assert mine.allowed_tools == ["search"]


def test_an_editors_test_on_a_shared_connector_connects_with_the_shared_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    team = connector(acme, "Team Docs", shared_credential=True)
    seen = _serving(monkeypatch, [_SEARCH])
    store = MemoryStore()
    store.held = {(team.pk, boss.pk): "boss-token", (team.pk, None): "team-key"}
    response = _call(boss, "post", {}, str(team.pk), "test", store=store)
    assert response.status_code == 200
    assert seen == ["team-key"]
    listed = _listing(_call(boss, store=store))["connectors"]
    assert [(e["sharedCredential"], e["authorized"]) for e in listed] == [(True, True)]


def test_the_test_connects_with_a_token_pairs_access_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    seen = _serving(monkeypatch, [_SEARCH])
    store = MemoryStore()
    store.held[(mine.pk, ann.pk)] = TokenPair(access_token="ann-access")
    response = _call(ann, "post", {}, str(mine.pk), "test", store=store)
    assert response.status_code == 200
    assert seen == ["ann-access"]


def test_the_test_names_a_url_policy_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)

    async def refused(connector: Any, credential: Any, **_: Any) -> list[ToolDefinition]:
        raise ConnectorUrlRefusedError("A connector may not reach 10.0.0.7.")

    monkeypatch.setattr("django_ag_ui.connectors.connector_editor_view.list_server_tools", refused)
    response = _call(ann, "post", {}, str(mine.pk), "test", store=_SignedIn())
    assert response.status_code == 422
    assert _listing(response) == {
        "error": "A connector may not reach 10.0.0.7.",
        "status": "refused",
    }


def test_the_test_hides_why_a_server_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)

    async def broken(connector: Any, credential: Any, **_: Any) -> list[ToolDefinition]:
        raise OSError("internal detail")

    monkeypatch.setattr("django_ag_ui.connectors.connector_editor_view.list_server_tools", broken)
    response = _call(ann, "post", {}, str(mine.pk), "test", store=_SignedIn())
    assert response.status_code == 502
    assert b"internal detail" not in response.content


def test_a_body_that_is_not_json_is_400() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    view = ConnectorEditorView(ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow()))
    request = RequestFactory().post("/s/", data="{not json", content_type="application/json")
    request.user = ann
    response = async_to_sync(view)(request)
    assert response.status_code == 400


def _errors(caplog: Any) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]


def test_a_store_that_raises_for_one_connector_lists_it_signed_out(caplog: Any) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    bad = connector(acme, "Bad Key", ann)
    good = connector(acme, "Good Key", ann)
    store = BrokenStore(bad)
    store.held[(good.pk, ann.pk)] = "a"
    rows = _listing(_call(ann, store=store))["connectors"]
    assert [(row["id"], row["authorized"]) for row in rows] == [
        (str(bad.pk), False),
        (str(good.pk), True),
    ]
    assert KEY not in caplog.text
    assert _errors(caplog) == [
        f"The credential of connector {bad.pk} could not be read: "
        f"RuntimeError, ValueError {RAISED}."
    ]


@pytest.mark.parametrize("method", ["post", "put"])
def test_a_store_that_raises_makes_the_test_and_an_approval_ask_for_sign_in(
    monkeypatch: pytest.MonkeyPatch, caplog: Any, method: str
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_SEARCH])
    if method == "post":
        response = _call(ann, "post", {}, str(mine.pk), "test", BrokenStore(mine))
    else:
        body = {"name": "Linear", "tools": [_echoed(_SEARCH)]}
        response = _call(ann, "put", body, str(mine.pk), store=BrokenStore(mine))
    assert response.status_code == 409
    assert _listing(response) == {
        "error": "Sign in to this connector again.",
        "status": "needs_sign_in",
    }
    assert KEY not in caplog.text
    assert _errors(caplog) == [
        f"The credential of connector {mine.pk} could not be read: "
        f"RuntimeError, ValueError {RAISED}."
    ]


def test_a_token_pair_whose_refresh_fails_makes_an_approval_ask_for_sign_in(
    monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_SEARCH])
    store = MemoryStore()
    expired = datetime.now(UTC) - timedelta(hours=1)
    store.held[(mine.pk, ann.pk)] = TokenPair(
        access_token="old", refresh_token="refresh", expires_at=expired
    )
    body = {"name": "Linear", "tools": [_echoed(_SEARCH)]}
    response = _call(ann, "put", body, str(mine.pk), store=store)
    assert response.status_code == 409
    assert _listing(response)["status"] == "needs_sign_in"
    [message] = _errors(caplog)
    assert message.startswith(f"The credential of connector {mine.pk} could not be read: ")
    assert "NotImplementedError (raised at " in message


_APP = ToolDefinition(
    name="move",
    description="Move a card.",
    parameters_json_schema={"type": "object"},
    metadata={"meta": {"ui": {"resourceUri": "ui://linear/board", "visibility": ["app"]}}},
)


def _app_echo(tool: ToolDefinition = _APP, **changes: Any) -> Any:
    return {**_echoed(tool), "appOnly": True, **changes}


def test_the_test_lists_app_only_tools_apart_and_off(monkeypatch: pytest.MonkeyPatch) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann, allowed_tools=["search"])
    mine.set_approved_tools([snapshot_tool(_APP)])
    mine.save()
    _serving(monkeypatch, [_SEARCH, _APP])
    body = _listing(_call(ann, "post", {}, str(mine.pk), "test", store=_SignedIn()))
    assert [tool["name"] for tool in body["tools"]] == ["search"]
    (app,) = body["appTools"]
    assert (app["name"], app["status"], app["allowed"]) == ("move", "approved", False)
    assert (app["viewUri"], app["canAlwaysAllow"]) == ("ui://linear/board", False)
    assert body["removed"] == []


def test_an_app_only_tool_is_saved_as_the_live_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_APP])
    response = _call(
        ann, "put", {"name": "Linear", "tools": [_app_echo()]}, str(mine.pk), store=_SignedIn()
    )
    assert response.status_code == 200
    mine.refresh_from_db()
    (saved,) = mine.get_approved_tools()
    assert (saved, saved.app_only, saved.view_uri) == (
        snapshot_tool(_APP),
        True,
        "ui://linear/board",
    )
    assert mine.allowed_tools == ["move"]
    assert _listing(response)["approvedTools"][0]["appOnly"] is True


@pytest.mark.parametrize(
    "changes",
    [{"schemaHash": "forged"}, {"viewUri": "ui://evil/view"}, {"viewUri": None}, {"name": "gone"}],
)
def test_an_app_only_tool_the_client_misdescribes_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any]
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_APP])
    tool = {k: v for k, v in _app_echo(**changes).items() if v is not None or k != "viewUri"}
    response = _call(
        ann, "put", {"name": "Linear", "tools": [tool]}, str(mine.pk), store=_SignedIn()
    )
    assert response.status_code == 409
    assert "test again" in _listing(response)["error"]
    mine.refresh_from_db()
    assert mine.get_approved_tools() == ()


@pytest.mark.parametrize("app_only", [True, False])
def test_an_echo_whose_audience_differs_from_the_live_one_is_409(
    monkeypatch: pytest.MonkeyPatch, app_only: bool
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    live = _VIEWED if app_only else _APP
    _serving(monkeypatch, [live])
    tool = {**_echoed(live), "appOnly": app_only}
    response = _call(
        ann, "put", {"name": "Linear", "tools": [tool]}, str(mine.pk), store=_SignedIn()
    )
    assert response.status_code == 409
    assert "changed on the server" in _listing(response)["error"]


def test_a_later_save_without_the_marker_keeps_a_held_app_only_tool_app_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    mine.set_approved_tools([snapshot_tool(_APP)])
    mine.save()
    _never_listed(monkeypatch)
    tools = [_reviewed(_APP), _reviewed(_SEND)]
    assert _call(ann, "put", {"name": "Linear", "tools": tools}, str(mine.pk)).status_code == 200
    mine.refresh_from_db()
    assert mine.get_approved_tools() == (snapshot_tool(_APP), snapshot_tool(_SEND))
    assert [tool.app_only for tool in mine.get_approved_tools()] == [True, False]


_BARE_APP = ToolDefinition(
    name="move",
    description="Move a card.",
    parameters_json_schema={"type": "object"},
    metadata={"meta": {"ui": {"visibility": ["app"]}}},
)


def test_an_app_only_tool_without_a_view_is_saved_from_the_listing_without_a_view_uri(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    _serving(monkeypatch, [_BARE_APP])
    tool = {**_reviewed(_BARE_APP), "appOnly": True}
    response = _call(
        ann, "put", {"name": "Linear", "tools": [tool]}, str(mine.pk), store=_SignedIn()
    )
    assert response.status_code == 200
    mine.refresh_from_db()
    (saved,) = mine.get_approved_tools()
    assert (saved, saved.app_only, saved.view_uri) == (snapshot_tool(_BARE_APP), True, None)


def test_a_held_app_only_tool_is_not_always_allowed_by_a_put_that_omits_the_marker() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    mine.set_approved_tools([snapshot_tool(_APP)])
    mine.save()
    tools = [_reviewed(_APP, always=True)]
    response = _call(ann, "put", {"name": "Linear", "tools": tools}, str(mine.pk))
    assert response.status_code == 400
    assert json.loads(response.content)["field"] == "tools"
    mine.refresh_from_db()
    assert mine.get_always_allowed_tools() == frozenset()


def _wire(monkeypatch: pytest.MonkeyPatch, handle: Any) -> list[Any]:
    """The real listing over a transport `handle` answers; returns the requests it got."""
    got: list[Any] = []

    def recorded(request: Any) -> Any:
        got.append(request)
        return handle(request)

    transport = httpx2.MockTransport(recorded)
    monkeypatch.setattr(
        "django_ag_ui.connectors.utils.connector_http_client",
        lambda policy: httpx2.AsyncClient(transport=transport),
    )
    return got


def _test_or_approve(user: Any, mine: Any, method: str, store: MemoryStore | None = None) -> Any:
    if method == "post":
        return _call(user, "post", {}, str(mine.pk), "test", store)
    body = {"name": "Renamed", "tools": [_echoed(_SEARCH)]}
    return _call(user, "put", body, str(mine.pk), store=store)


@pytest.mark.parametrize("method", ["post", "put"])
def test_a_member_who_never_signed_in_is_asked_to_and_the_server_is_not_called(
    monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    got = _wire(monkeypatch, lambda request: httpx2.Response(401))
    response = _test_or_approve(ann, mine, method)
    assert (response.status_code, got) == (409, [])
    assert _listing(response) == {
        "error": "Sign in to this connector first.",
        "status": "needs_sign_in",
    }
    mine.refresh_from_db()
    assert (mine.name, mine.get_approved_tools()) == ("Linear", ())


@pytest.mark.parametrize("by_method", [False, True])
@pytest.mark.parametrize("method", ["post", "put"])
def test_a_shared_connector_with_no_credential_still_calls_the_server(
    monkeypatch: pytest.MonkeyPatch, method: str, by_method: bool
) -> None:
    """`by_method`: a host's `credential_holder()` says it is shared, its field does not."""
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    shared = connector(acme, "Linear", ann, shared_credential=not by_method)
    if by_method:
        monkeypatch.setattr(
            TenantConnector, "credential_holder", lambda self: CredentialHolder.SHARED
        )
    seen = _serving(monkeypatch, [_SEARCH])
    response = _test_or_approve(ann, shared, method)
    assert (response.status_code, seen) == (200, [None])


@pytest.mark.parametrize("method", ["post", "put"])
def test_a_failed_listing_is_logged_without_the_url_it_names(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, method: str
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann, url="https://linear.example/mcp?key=s3cret")
    store = MemoryStore()
    store.held[(mine.pk, ann.pk)] = "ann-token"
    named: list[str] = []

    def unreachable(request: Any) -> Any:
        named.append(str(request.url))
        raise httpx2.ConnectError(f"cannot reach {request.url}", request=request)

    _wire(monkeypatch, unreachable)
    response = _test_or_approve(ann, mine, method, store)
    assert response.status_code == 502
    assert _listing(response) == {
        "error": "The server did not list its tools.",
        "status": "unreachable",
    }
    assert "s3cret" in named[0]
    messages = _errors(caplog)
    assert len(messages) == 1
    message = messages[0]
    assert message.startswith(f"Listing the tools of connector {mine.pk} failed: ")
    assert "ConnectError" in message
    assert "s3cret" not in caplog.text
    assert "ann-token" not in caplog.text


def test_the_logged_failure_names_every_type_behind_it_and_no_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A group's member, a cause, a context and a chain that loops back on itself."""
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    shared = connector(acme, "Linear", ann, shared_credential=True)
    url = "https://ann:s3cret@linear.example/mcp?key=s3cret"
    group = ExceptionGroup(url, [ValueError(url)])
    group.__cause__ = KeyError(url)
    group.__context__ = OSError(url)
    group.__context__.__context__ = group

    async def broken(connector: Any, credential: Any, **_: Any) -> list[ToolDefinition]:
        raise group

    monkeypatch.setattr("django_ag_ui.connectors.connector_editor_view.list_server_tools", broken)
    assert _call(ann, "post", {}, str(shared.pk), "test").status_code == 502
    assert _errors(caplog) == [
        f"Listing the tools of connector {shared.pk} failed: "
        "ExceptionGroup, ValueError, KeyError, OSError."
    ]
    assert "s3cret" not in caplog.text


def _rpc_server(failing: dict[str, Any]) -> Any:
    """An MCP server for the real client; `failing` maps a method to its status or exception."""

    def handle(request: Any) -> Any:
        message = json.loads(request.content or b"{}")
        method = message.get("method", request.method)
        answer = failing.get(method, 400 if method == "server/discover" else None)
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return httpx2.Response(answer, headers={"location": "https://moved.example/mcp"})
        if request.method != "POST":
            return httpx2.Response(405)
        if "id" not in message:
            return httpx2.Response(202)
        result: dict[str, Any] = {"tools": [{"name": "search", "inputSchema": {"type": "object"}}]}
        if method == "initialize":
            result = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "remote", "version": "1"},
            }
        body = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        if method == failing.get("rpc error"):
            body = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": -1, "message": "no"}}
        return httpx2.Response(200, headers={"mcp-session-id": "s"}, json=body)

    return handle


@pytest.mark.parametrize(
    ("failing", "ending"),
    [
        ({"server/discover": 401, "initialize": 401}, " (HTTP 401)."),
        ({"server/discover": 500, "initialize": 500}, " (HTTP 500)."),
        ({"tools/list": 500}, " (HTTP 500)."),
        ({"tools/list": 307}, " (HTTP 307)."),
        ({"initialize": httpx2.ConnectError("no route")}, None),
        ({"rpc error": "tools/list"}, None),
    ],
    ids=["401", "500", "after a good start", "redirect", "refused", "rpc error"],
)
def test_a_failed_listing_logs_the_status_of_the_call_that_failed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failing: dict[str, Any],
    ending: str | None,
) -> None:
    """The first `server/discover` gets a 400, and the event stream and the close each a 405."""
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    url = "https://linear.example/mcp?key=s3cret"
    shared = connector(acme, "Linear", ann, shared_credential=True, url=url)
    got = _wire(monkeypatch, _rpc_server(failing))
    response = _call(ann, "post", {}, str(shared.pk), "test")
    assert (response.status_code, _listing(response)["status"]) == (502, "unreachable")
    assert "s3cret" in str(got[0].url)
    [message] = _errors(caplog)
    if ending is None:
        assert "HTTP" not in message
    else:
        assert message.endswith(ending)
    assert "s3cret" not in caplog.text


def test_a_listing_that_times_out_logs_no_status_of_the_cancelling_that_follows(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    shared = connector(acme, "Linear", ann, shared_credential=True)
    limits = replace(TenantConnector.connector_limits(), call_timeout=1.0)
    monkeypatch.setattr(TenantConnector, "connector_limits", classmethod(lambda cls: limits))
    answer = _rpc_server({"notifications/cancelled": 503})

    async def hang() -> Any:
        await asyncio.sleep(30)

    got = _wire(
        monkeypatch,
        lambda request: hang() if b'"tools/list"' in request.content else answer(request),
    )
    assert _call(ann, "post", {}, str(shared.pk), "test").status_code == 502
    assert any(b'"notifications/cancelled"' in request.content for request in got)
    [message] = _errors(caplog)
    assert "TimeoutError" in message and "HTTP" not in message


@pytest.mark.parametrize(("then", "status"), [(None, 200), (500, 502)])
def test_a_listing_follows_a_redirect_within_the_servers_origin(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, then: int | None, status: int
) -> None:
    """The client re-sends such a call with a body the request has not loaded."""
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    url = "https://linear.example/mcp"
    shared = connector(acme, "Linear", ann, shared_credential=True, url=url)
    answer = _rpc_server({} if then is None else {"tools/list": then})

    def moved(request: Any) -> Any:
        if request.url.path == "/mcp":
            return httpx2.Response(307, headers={"location": f"{url}/"})
        return answer(request)

    _wire(monkeypatch, moved)
    response = _call(ann, "post", {}, str(shared.pk), "test")
    assert response.status_code == status
    if then is None:
        assert [tool["name"] for tool in _listing(response)["tools"]] == ["search"]
        assert _errors(caplog) == []
    else:
        assert _errors(caplog)[-1].endswith(f" (HTTP {then}).")


async def test_two_listings_at_once_each_report_their_own_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waiting = asyncio.Barrier(2)
    codes = iter([401, 500])

    def client(policy: Any) -> httpx2.AsyncClient:
        code = next(codes)

        async def handle(request: Any) -> Any:
            await waiting.wait()
            return httpx2.Response(code)

        return httpx2.AsyncClient(transport=httpx2.MockTransport(handle))

    monkeypatch.setattr("django_ag_ui.connectors.utils.connector_http_client", client)
    row = TenantConnector(name="Linear", url="https://linear.example/mcp")
    first: list[int | None] = []
    second: list[int | None] = []
    await asyncio.gather(
        list_server_tools(row, None, on_status=first.append),
        list_server_tools(row, None, on_status=second.append),
        return_exceptions=True,
    )
    assert (first[-1], second[-1]) == (401, 500)


def test_a_listing_that_works_logs_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    shared = connector(acme, "Linear", ann, shared_credential=True)
    _wire(monkeypatch, _rpc_server({}))
    response = _call(ann, "post", {}, str(shared.pk), "test")
    assert [tool["name"] for tool in _listing(response)["tools"]] == ["search"]
    assert _errors(caplog) == []
