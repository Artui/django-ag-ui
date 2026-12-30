from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django_spec_agents.connectors import snapshot_tool
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.connectors import ConnectorEditorView, ConnectorMount
from django_ag_ui.connectors.utils import json_object
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, connector
from tests.connectors.test_connector_editor_view import _serving, _SignedIn
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)

_MODULE = "django_ag_ui.connectors.connector_editor_view"
_SEARCH = ToolDefinition(
    name="search", description="Find.", parameters_json_schema={"type": "object"}
)
_SNAPSHOT = snapshot_tool(_SEARCH)
_TOOL = {"name": "search", "schemaHash": _SNAPSHOT.schema_hash}
_PUT = {"name": "Linear 2", "tools": [{**_TOOL, "allowed": True, "alwaysAllowed": True}]}


@pytest.fixture(autouse=True)
def _listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_PUT` always allows a tool, so the server is listed for it."""
    _serving(monkeypatch, [_SEARCH])


def _mine() -> tuple[Any, TenantConnector]:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    return ann, connector(acme, "Linear", ann)


def _call(user: Any, method: str, body: Any, pk: Any) -> tuple[int, dict[str, Any]]:
    mount = ConnectorMount(TenantConnectorPolicy(), _SignedIn(), FakeFlow())
    view = ConnectorEditorView(mount, csrf_exempt=False)
    response = async_to_sync(view)(request_as(user, method, body), str(pk))
    return response.status_code, json.loads(response.content)


def _before_the_write(monkeypatch: pytest.MonkeyPatch, meanwhile: Any) -> None:
    """A write reads its body after its row, so `meanwhile` runs between that read and the save."""

    def read(request: Any) -> dict[str, Any]:
        monkeypatch.setattr(f"{_MODULE}.json_object", json_object)
        meanwhile()
        return json_object(request)

    monkeypatch.setattr(f"{_MODULE}.json_object", read)


def _after_the_save(monkeypatch: pytest.MonkeyPatch, meanwhile: Any) -> None:
    save = TenantConnector.save

    def saved(self: TenantConnector, *args: Any, **kwargs: Any) -> None:
        save(self, *args, **kwargs)
        meanwhile(TenantConnector.objects.filter(pk=self.pk))

    monkeypatch.setattr(TenantConnector, "save", saved)


def test_a_patch_answers_with_what_a_put_saved_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann, mine = _mine()

    def put() -> None:
        assert _call(ann, "put", _PUT, mine.pk)[0] == 200

    _before_the_write(monkeypatch, put)
    status, entry = _call(ann, "patch", {"enabled": False}, mine.pk)
    assert (status, entry["enabled"], entry["name"]) == (200, False, "Linear 2")
    assert entry["approvedTools"] == [{**_TOOL, "appOnly": False}]
    assert (entry["allowedTools"], entry["alwaysAllowedTools"]) == (["search"], ["search"])


def test_a_patch_answers_with_the_enabled_stored_after_its_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann, mine = _mine()
    _after_the_save(monkeypatch, lambda rows: rows.update(enabled=True))
    status, entry = _call(ann, "patch", {"enabled": False}, mine.pk)
    assert (status, entry["enabled"]) == (200, True)


def test_a_row_deleted_after_the_patch_saved_it_is_404(monkeypatch: pytest.MonkeyPatch) -> None:
    ann, mine = _mine()
    _after_the_save(monkeypatch, lambda rows: rows.delete())
    assert _call(ann, "patch", {"enabled": False}, mine.pk) == (404, {"error": "not found"})


class _ReplicaBehind:
    """Sends the read of a row already held to a replica, which the tests do not have."""

    def db_for_read(self, model: Any, **hints: Any) -> str | None:
        return "replica" if model is TenantConnector and "instance" in hints else None


@pytest.mark.parametrize(("method", "body"), [("put", _PUT), ("patch", {"enabled": False})])
def test_a_write_reads_its_answer_from_the_database_it_wrote(
    settings: Any, method: str, body: dict[str, Any]
) -> None:
    ann, mine = _mine()
    settings.DATABASE_ROUTERS = [_ReplicaBehind()]
    status, entry = _call(ann, method, body, mine.pk)
    assert (status, entry["enabled"]) == (200, method == "put")


def test_a_put_on_a_deleted_row_is_404_when_its_url_is_now_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no stored row to compare, `full_clean` checks the URL as a new one."""
    ann, mine = _mine()
    TenantConnector.objects.filter(pk=mine.pk).update(url="https://inside.example/mcp")
    full_clean = TenantConnector.full_clean

    def deleted_then_cleaned(self: TenantConnector, *args: Any, **kwargs: Any) -> None:
        TenantConnector.objects.filter(pk=self.pk).delete()
        full_clean(self, *args, **kwargs)

    monkeypatch.setattr(TenantConnector, "full_clean", deleted_then_cleaned)
    assert _call(ann, "put", _PUT, mine.pk) == (404, {"error": "not found"})
    assert not TenantConnector.objects.exists()
