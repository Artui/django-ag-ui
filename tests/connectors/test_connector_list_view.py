from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser
from django_spec_agents.connectors import ApprovedTool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import FunctionModel

from django_ag_ui import AGUIServer
from django_ag_ui.connectors import ConnectorListView, ConnectorMount
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import BrokenStore, FakeFlow, MemoryStore, connector
from tests.raise_quoting_a_key import KEY, RAISED
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)


def _list(user: Any, store: MemoryStore, method: str = "get") -> Any:
    mount = ConnectorMount(TenantConnectorPolicy(), store, FakeFlow())
    return async_to_sync(ConnectorListView(mount, csrf_exempt=False))(request_as(user, method))


def _team(tenant: Tenant, **fields: Any) -> Any:
    team = connector(tenant, "Team Docs", url="https://docs.example/mcp?key=s3cret", **fields)
    team.set_approved_tools([ApprovedTool("search", "h1"), ApprovedTool("send", "h2")])
    team.allowed_tools = ["search", "gone"]
    team.save()
    return team


def test_a_member_lists_every_visible_connector_and_a_team_one_without_its_url() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Ann Notes", ann)
    team = _team(acme, enabled=False)
    connector(Tenant.objects.create(name="other"), "Elsewhere")
    store = MemoryStore()
    store.held[(team.pk, ann.pk)] = "a"
    response = _list(ann, store)
    rows = json.loads(response.content)["connectors"]
    assert rows[0]["id"] == str(mine.pk)
    assert (rows[0]["editable"], rows[0]["url"]) == (True, "https://ann-notes.example/mcp")
    assert rows[1] == {
        "id": str(team.pk),
        "name": "Team Docs",
        "host": "docs.example",
        "enabled": False,
        "editable": False,
        "sharedCredential": False,
        "authorized": True,
        "tools": ["search"],
        "appTools": [],
    }
    assert b"s3cret" not in response.content


def test_a_read_only_row_lists_an_allowed_app_only_tool_apart_from_the_models_tools() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    team = _team(acme)
    team.set_approved_tools(
        [
            ApprovedTool("search", "h1"),
            ApprovedTool("move", "h3", None, True),
            ApprovedTool("drag", "h4", None, True),
        ]
    )
    team.allowed_tools = ["search", "move"]
    team.save()
    (row,) = json.loads(_list(ann, MemoryStore()).content)["connectors"]
    assert (row["tools"], row["appTools"]) == (["search"], ["move"])


def test_an_editor_lists_the_team_connector_as_the_editor_serves_it() -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    team = _team(acme, shared_credential=True)
    store = MemoryStore()
    store.held[(team.pk, boss.pk)] = "own"
    row = json.loads(_list(boss, store).content)["connectors"][0]
    assert (row["editable"], row["sharedCredential"], row["authorized"]) == (True, True, False)
    assert row["approvedTools"] == [
        {"name": "search", "schemaHash": "h1", "appOnly": False},
        {"name": "send", "schemaHash": "h2", "appOnly": False},
    ]


def test_a_member_sees_a_shared_credential_connected_for_the_team() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    team = _team(acme, shared_credential=True)
    store = MemoryStore()
    store.held[(team.pk, None)] = "team-key"
    row = json.loads(_list(ann, store).content)["connectors"][0]
    assert (row["editable"], row["sharedCredential"], row["authorized"]) == (False, True, True)


def test_only_get_is_served() -> None:
    ann = member("ann", Tenant.objects.create(name="acme"))
    assert _list(ann, MemoryStore(), method="post").status_code == 405


def test_an_anonymous_caller_is_401() -> None:
    assert _list(AnonymousUser(), MemoryStore()).status_code == 401


def _resolve(patterns: list[Any], path: str) -> Any:
    return next(match for p in patterns if (match := p.resolve(path)) is not None)


def _through(patterns: list[Any], user: Any, method: str, path: str) -> Any:
    match = _resolve(patterns, path)
    return async_to_sync(match.func)(request_as(user, method, path=path), **match.kwargs)


def test_without_the_editor_a_member_lists_connects_and_signs_out() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    team = _team(acme)
    store = MemoryStore()
    mount = ConnectorMount(TenantConnectorPolicy(), store, FakeFlow())
    model = FunctionModel(lambda messages, info: None)
    patterns, _, _ = AGUIServer(
        ToolRegistry(), model=model, connectors=mount, csrf_exempt=False
    ).urls
    listed = json.loads(_through(patterns, ann, "get", "connectors/available/").content)
    assert [(row["id"], "url" in row) for row in listed["connectors"]] == [(str(team.pk), False)]
    item = f"connectors/{team.pk}/"
    assert _through(patterns, ann, "get", f"{item}authorize/").status_code == 302
    assert _through(patterns, ann, "get", f"{item}callback/").status_code == 200
    assert store.held == {(team.pk, ann.pk): f"token-for-{team.pk}"}
    assert _through(patterns, ann, "delete", f"{item}authorize/").status_code == 204
    assert store.held == {}


def test_a_store_that_raises_for_one_connector_lists_it_signed_out(caplog: Any) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    bad = connector(acme, "Bad Key", ann)
    good = connector(acme, "Good Key", ann)
    store = BrokenStore(bad)
    store.held[(good.pk, ann.pk)] = "a"
    rows = json.loads(_list(ann, store).content)["connectors"]
    assert [(row["id"], row["authorized"]) for row in rows] == [
        (str(bad.pk), False),
        (str(good.pk), True),
    ]
    assert KEY not in caplog.text
    assert [r.getMessage() for r in caplog.records if r.levelname == "ERROR"] == [
        f"The credential of connector {bad.pk} could not be read: "
        f"RuntimeError, ValueError {RAISED}."
    ]
