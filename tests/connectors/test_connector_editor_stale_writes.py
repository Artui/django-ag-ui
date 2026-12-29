from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.db import DatabaseError, transaction
from django_spec_agents.connectors import snapshot_tool
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.connectors import ConnectorEditorView, ConnectorMount
from django_ag_ui.connectors.utils import json_object
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)

_MODULE = "django_ag_ui.connectors.connector_editor_view"
_VIEWED = ToolDefinition(
    name="search",
    description="Find.",
    parameters_json_schema={"type": "object"},
    metadata={"meta": {"ui": {"resourceUri": "ui://linear/search"}}},
)
_PATCH = {"enabled": False}


def _put(name: str = "Linear 2") -> dict[str, Any]:
    """Its tool echoes `viewUri`, so the PUT asks the server between its read and its save."""
    snapshot = snapshot_tool(_VIEWED)
    tool = {"name": "search", "schemaHash": snapshot.schema_hash, "viewUri": snapshot.view_uri}
    return {"name": name, "tools": [{**tool, "allowed": True, "alwaysAllowed": False}]}


def _view(store: MemoryStore) -> ConnectorEditorView:
    mount = ConnectorMount(TenantConnectorPolicy(), store, FakeFlow())
    return ConnectorEditorView(mount, csrf_exempt=False)


def _call(user: Any, method: str, body: Any, pk: Any, store: MemoryStore | None = None) -> Any:
    view = _view(store or MemoryStore())
    return async_to_sync(view)(request_as(user, method, body), str(pk))


def _listed(monkeypatch: pytest.MonkeyPatch, *meanwhile: Any) -> None:
    """Serve `_VIEWED`, first sending each `(user, method, body, pk, store)` through the view."""

    async def listed(connector: Any, credential: Any, **_: Any) -> list[ToolDefinition]:
        for user, method, body, pk, store in meanwhile:
            response = await _view(store)(request_as(user, method, body), str(pk))
            assert response.status_code in (200, 204)
        return [_VIEWED]

    monkeypatch.setattr(f"{_MODULE}.list_server_tools", listed)


def _deleted_before_the_toggle(monkeypatch: pytest.MonkeyPatch, pk: Any) -> None:
    """The PATCH reads its body after its row, so the row goes between the read and the save."""

    def read(request: Any) -> dict[str, Any]:
        TenantConnector.objects.filter(pk=pk).delete()
        return json_object(request)

    monkeypatch.setattr(f"{_MODULE}.json_object", read)


def _mine() -> tuple[Any, TenantConnector]:
    """Ann's connector, shared: an empty store still lets a PUT ask its server."""
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    return ann, connector(acme, "Linear", ann, shared_credential=True)


def test_a_put_leaves_off_what_a_patch_turned_off_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann, mine = _mine()
    read_at = mine.updated_at
    _listed(monkeypatch, (ann, "patch", _PATCH, mine.pk, MemoryStore()))
    response = _call(ann, "put", _put(), mine.pk)
    mine.refresh_from_db()
    assert mine.enabled is False
    assert (response.status_code, json.loads(response.content)["enabled"]) == (200, False)
    assert (mine.name, mine.allowed_tools, mine.always_allowed_tools) == (
        "Linear 2",
        ["search"],
        [],
    )
    assert mine.get_approved_tools() == (snapshot_tool(_VIEWED),)
    assert mine.updated_at > read_at


def test_a_put_on_a_row_deleted_meanwhile_is_404_and_inserts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann, mine = _mine()
    store = MemoryStore()
    store.held[(mine.pk, ann.pk)] = "secret-token"
    _listed(monkeypatch, (ann, "delete", {}, mine.pk, store))
    response = _call(ann, "put", _put(), mine.pk, store)
    assert not TenantConnector.objects.exists()
    assert store.revoked == [(mine.pk, ann.pk)]
    assert (response.status_code, json.loads(response.content)) == (404, {"error": "not found"})


def test_a_patch_on_a_row_deleted_meanwhile_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    ann, mine = _mine()
    _deleted_before_the_toggle(monkeypatch, mine.pk)
    response = _call(ann, "patch", _PATCH, mine.pk)
    assert (response.status_code, json.loads(response.content)) == (404, {"error": "not found"})
    assert not TenantConnector.objects.exists()


def test_a_deleted_row_is_404_inside_a_hosts_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    ann, mine = _mine()
    _deleted_before_the_toggle(monkeypatch, mine.pk)
    with transaction.atomic():
        assert _call(ann, "patch", _PATCH, mine.pk).status_code == 404


def test_a_deleted_row_is_404_when_its_url_is_now_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no stored row to compare, `AbstractConnector.save` checks the URL again."""
    ann, mine = _mine()
    TenantConnector.objects.filter(pk=mine.pk).update(url="https://inside.example/mcp")
    _deleted_before_the_toggle(monkeypatch, mine.pk)
    assert _call(ann, "patch", _PATCH, mine.pk).status_code == 404
    assert not TenantConnector.objects.exists()


def test_a_row_deleted_after_the_put_saved_it_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    ann, mine = _mine()
    save = TenantConnector.save

    def saved_then_deleted(self: TenantConnector, *args: Any, **kwargs: Any) -> None:
        save(self, *args, **kwargs)
        TenantConnector.objects.filter(pk=self.pk).delete()

    monkeypatch.setattr(TenantConnector, "save", saved_then_deleted)
    _listed(monkeypatch)
    assert _call(ann, "put", _put(), mine.pk).status_code == 404


@pytest.mark.parametrize(("method", "body"), [("put", _put()), ("patch", _PATCH)])
def test_another_database_error_still_propagates(
    monkeypatch: pytest.MonkeyPatch, method: str, body: dict[str, Any]
) -> None:
    ann, mine = _mine()

    def broken(self: TenantConnector, *args: Any, **kwargs: Any) -> None:
        raise DatabaseError("disk full")

    monkeypatch.setattr(TenantConnector, "save", broken)
    _listed(monkeypatch)
    with pytest.raises(DatabaseError, match="disk full"):
        _call(ann, method, body, mine.pk)


def test_a_put_still_validates_before_it_saves(monkeypatch: pytest.MonkeyPatch) -> None:
    ann, mine = _mine()
    _listed(monkeypatch)
    response = _call(ann, "put", _put("x" * 300), mine.pk)
    assert (response.status_code, json.loads(response.content)["field"]) == (400, "name")
    mine.refresh_from_db()
    assert mine.name == "Linear"
