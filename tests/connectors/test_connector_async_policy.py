from __future__ import annotations

import gc
import json
from collections.abc import Iterator
from typing import Any

import pytest
from asgiref.sync import sync_to_async

from django_ag_ui.connectors import (
    CONNECTOR_FIELD,
    ConnectorAuthorizationView,
    ConnectorListView,
)
from django_ag_ui.connectors.run_connectors import _Listed
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import connector
from tests.connectors.test_connector_always_allow_hint import _page, _sent, _Server
from tests.skillapp.people import request_as

pytestmark = pytest.mark.django_db(transaction=True)


class _AsyncWrite(TenantConnectorPolicy):
    async def can_write(self, request: Any, connector: Any) -> bool:  # ty: ignore[invalid-method-override]
        return True


class _AsyncByName(TenantConnectorPolicy):
    async def can_always_allow(  # ty: ignore[invalid-method-override]
        self, request: Any, connector: Any, tool_name: str
    ) -> bool:
        return True


class _AsyncByTool(TenantConnectorPolicy):
    async def can_always_allow_tool(self, request: Any, connector: Any, tool: Any) -> bool:
        return True


@pytest.fixture(autouse=True)
def _nothing_is_left_unawaited(recwarn: pytest.WarningsRecorder) -> Iterator[None]:
    yield
    gc.collect()
    assert [str(w.message) for w in recwarn if "never awaited" in str(w.message)] == []


async def test_an_async_can_write_admits_no_one_to_the_editor() -> None:
    page = await _page(policy=_AsyncWrite())
    assert json.loads((await page.editor("get")).content) == {"connectors": []}
    assert (await page.save([])).status_code == 404
    created = await page.editor("post", {"name": "Docs", "url": "https://docs.example/mcp"})
    assert created.status_code == 403
    assert await TenantConnector.objects.acount() == 1


async def test_an_async_can_write_lists_a_row_as_read_only_without_its_url() -> None:
    page = await _page(policy=_AsyncWrite())
    response = await ConnectorListView(page.mount, csrf_exempt=False)(request_as(page.user, "get"))
    (row,) = json.loads(response.content)["connectors"]
    assert row["editable"] is False
    assert "url" not in row


async def test_an_async_can_write_lets_no_one_connect_a_shared_credential() -> None:
    page = await _page(policy=_AsyncWrite())
    tenant = page.row.tenant
    team = await sync_to_async(connector)(tenant, "Team Docs", shared_credential=True)
    view = ConnectorAuthorizationView(page.mount, callback=False, csrf_exempt=False)
    response = await view(request_as(page.user, "post", {"token": "t"}), str(team.pk))
    assert response.status_code == 403
    assert (team.pk, None) not in page.mount.store.held


@pytest.mark.parametrize("policy", [_AsyncByName, _AsyncByTool])
async def test_an_async_answer_about_a_tool_is_no_yes_in_the_editor(
    monkeypatch: pytest.MonkeyPatch, policy: Any
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(policy=policy())
    response = await page.editor("post", {}, str(page.row.pk), "test")
    (tool,) = json.loads(response.content)["tools"]
    assert tool["canAlwaysAllow"] is False
    response = await page.save([_sent(server.approved("search"), always=True)])
    assert (response.status_code, json.loads(response.content)["field"]) == (403, "tools")
    await page.row.arefresh_from_db()
    assert page.row.always_allowed_tools == []


@pytest.mark.parametrize(
    ("policy", "editable"), [(_AsyncWrite, False), (_AsyncByName, True), (_AsyncByTool, True)]
)
async def test_a_run_counts_an_async_answer_as_no(
    monkeypatch: pytest.MonkeyPatch, policy: Any, editable: bool
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), always=("search",), policy=policy())
    (interrupt,) = await page.parked("search")
    stamp = interrupt["metadata"][CONNECTOR_FIELD]
    assert (stamp["editable"], stamp["canAlwaysAllow"]) == (editable, False)
    assert server.called == []


async def test_the_policy_a_run_hands_on_answers_no_for_an_async_method() -> None:
    page = await _page()
    request = request_as(page.user, "get")
    ask = sync_to_async(lambda: _Listed(_AsyncWrite(), []).can_write(request, page.row))
    assert await ask() is False
    assert _Listed(_AsyncByName(), []).can_always_allow(request, page.row, "search") is False
