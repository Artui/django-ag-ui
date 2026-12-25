from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django_spec_agents.connectors import CredentialHolder

from django_ag_ui.connectors import (
    CONNECTOR_FIELD,
    ConnectorAuthorizationView,
    ConnectorEditorView,
    ConnectorListView,
    ConnectorMount,
)
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.connectors.test_connector_runs import _resolver, _run
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)

_STEPS = [(False, "get"), (False, "post"), (False, "delete"), (True, "get")]


def _hold(monkeypatch: pytest.MonkeyPatch, holder: CredentialHolder) -> None:
    """The host's model answers `holder` itself, whatever `shared_credential` says."""
    monkeypatch.setattr(TenantConnector, "credential_holder", lambda self: holder)


def _mount(store: MemoryStore) -> ConnectorMount:
    return ConnectorMount(TenantConnectorPolicy(), store, FakeFlow())


def _authorize(user: Any, row: Any, store: MemoryStore, *, callback: bool, method: str) -> Any:
    view = ConnectorAuthorizationView(_mount(store), callback=callback, csrf_exempt=False)
    body = {} if method == "post" else None
    return async_to_sync(view)(request_as(user, method, body), str(row.pk))


def _available(user: Any, store: MemoryStore) -> dict[str, Any]:
    view = ConnectorListView(_mount(store), csrf_exempt=False)
    (row,) = json.loads(async_to_sync(view)(request_as(user, "get")).content)["connectors"]
    return row


def _editor(user: Any, method: str, body: Any = None, connector_id: str | None = None) -> Any:
    view = ConnectorEditorView(_mount(MemoryStore()), csrf_exempt=False)
    return async_to_sync(view)(request_as(user, method, body), connector_id)


@pytest.mark.parametrize(("callback", "method"), _STEPS)
def test_a_member_is_403_on_a_credential_the_host_says_is_shared(
    monkeypatch: pytest.MonkeyPatch, callback: bool, method: str
) -> None:
    _hold(monkeypatch, CredentialHolder.SHARED)
    acme = Tenant.objects.create(name="acme")
    team = connector(acme, "Team Docs")
    store = MemoryStore()
    store.held[(team.pk, None)] = "team-key"
    response = _authorize(member("ann", acme), team, store, callback=callback, method=method)
    assert store.held == {(team.pk, None): "team-key"}
    assert response.status_code == 403
    assert json.loads(response.content) == {"error": "Only an editor connects a shared credential."}


@pytest.mark.parametrize(("callback", "method"), [(False, "post"), (True, "get")])
def test_an_editor_sets_and_removes_a_credential_the_host_says_is_shared(
    monkeypatch: pytest.MonkeyPatch, callback: bool, method: str
) -> None:
    _hold(monkeypatch, CredentialHolder.SHARED)
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    team = connector(acme, "Team Docs")
    store = MemoryStore()
    assert _authorize(boss, team, store, callback=callback, method=method).status_code == 200
    assert store.held == {(team.pk, None): f"token-for-{team.pk}"}
    assert _authorize(boss, team, store, callback=False, method="delete").status_code == 204
    assert store.held == {}


def test_both_lists_say_the_credential_is_shared(monkeypatch: pytest.MonkeyPatch) -> None:
    _hold(monkeypatch, CredentialHolder.SHARED)
    acme = Tenant.objects.create(name="acme")
    ann, boss = member("ann", acme), member("boss", acme, admin=True)
    connector(acme, "Team Docs")
    read_only = _available(ann, MemoryStore())
    assert (read_only["editable"], read_only["sharedCredential"]) == (False, True)
    editable = _available(boss, MemoryStore())
    assert (editable["editable"], editable["sharedCredential"]) == (True, True)
    (entry,) = json.loads(_editor(boss, "get").content)["connectors"]
    assert entry["sharedCredential"] is True


async def test_a_calls_metadata_says_the_credential_is_shared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _hold(monkeypatch, CredentialHolder.SHARED)
    monkeypatch.setattr("django_ag_ui.connectors.run_connectors.connector_toolsets", _resolver([]))
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    await sync_to_async(connector)(acme, "Linear", url="https://linear.example/mcp")
    frames = await _run(ann, [])
    start = next(frame for frame in frames if frame["type"] == "TOOL_CALL_START")
    assert start["metadata"][CONNECTOR_FIELD]["sharedCredential"] is True


@pytest.mark.parametrize(
    ("flag", "holder", "listed"),
    [
        (False, CredentialHolder.SHARED, True),
        (True, CredentialHolder.REQUESTER, False),
        (True, CredentialHolder.AGENT, False),
    ],
)
def test_a_put_takes_the_listed_value_and_refuses_the_other(
    monkeypatch: pytest.MonkeyPatch, flag: bool, holder: CredentialHolder, listed: bool
) -> None:
    _hold(monkeypatch, holder)
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    team = connector(acme, "Team Docs", shared_credential=flag)
    (entry,) = json.loads(_editor(boss, "get").content)["connectors"]
    assert entry["sharedCredential"] is listed
    body = {"name": "Renamed", "sharedCredential": listed, "tools": []}
    assert _editor(boss, "put", body, str(team.pk)).status_code == 200
    refused = _editor(boss, "put", {**body, "sharedCredential": not listed}, str(team.pk))
    assert refused.status_code == 400
    assert json.loads(refused.content)["field"] == "sharedCredential"
    team.refresh_from_db()
    assert (team.name, team.shared_credential) == ("Renamed", flag)


@pytest.mark.parametrize("holder", [CredentialHolder.REQUESTER, CredentialHolder.AGENT])
@pytest.mark.parametrize("flag", [False, True])
def test_a_member_connects_and_signs_out_only_their_own_where_it_is_not_shared(
    monkeypatch: pytest.MonkeyPatch, holder: CredentialHolder, flag: bool
) -> None:
    _hold(monkeypatch, holder)
    acme = Tenant.objects.create(name="acme")
    ann, boss = member("ann", acme), member("boss", acme, admin=True)
    team = connector(acme, "Team Docs", shared_credential=flag)
    store = MemoryStore()
    others = {(team.pk, None): "team-key", (team.pk, boss.pk): "boss-key"}
    store.held = dict(others)
    assert _available(ann, store)["sharedCredential"] is False
    assert _authorize(ann, team, store, callback=False, method="post").status_code == 200
    assert store.held == {**others, (team.pk, ann.pk): f"token-for-{team.pk}"}
    assert _available(ann, store)["authorized"] is True
    assert _authorize(ann, team, store, callback=False, method="delete").status_code == 204
    assert store.held == others
