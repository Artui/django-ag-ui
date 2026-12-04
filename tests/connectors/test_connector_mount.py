from __future__ import annotations

import contextlib
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.middleware.csrf import CsrfViewMiddleware
from django.test import RequestFactory
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import FunctionModel

from django_ag_ui import AGUIServer
from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.connectors import CONNECTORS_CHANGED_EVENT_NAME, ConnectorMount
from django_ag_ui.connectors.utils import announce_connector_changed
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.skillapp.models import Tenant

_IDLE = FunctionModel(lambda messages, info: None)


def _mount() -> ConnectorMount:
    return ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow())


def _routes(**options: Any) -> dict[str, Any]:
    patterns, _, _ = AGUIServer(ToolRegistry(), model=_IDLE, **options).urls
    return {pattern.name: pattern for pattern in patterns}


def test_no_connector_routes_without_connectors() -> None:
    assert not {name for name in _routes(csrf_exempt=False) if name.startswith("connector")}


def test_connectors_mount_authorize_and_callback_and_the_editor_on_request() -> None:
    plain = _routes(connectors=_mount(), csrf_exempt=False)
    assert {"connectors_available", "connector_authorize", "connector_callback"} <= set(plain)
    assert "connectors" not in plain
    edited = _routes(connectors=_mount(), connector_editor=True, csrf_exempt=False)
    assert {"connectors", "connector", "connector_test"} <= set(edited)
    assert edited["connector_test"].default_args == {"action": "test"}
    assert str(edited["connector_callback"].pattern) == "connectors/<str:connector_id>/callback/"


def test_available_is_never_read_as_a_connector_id() -> None:
    patterns, _, _ = AGUIServer(
        ToolRegistry(), model=_IDLE, connectors=_mount(), connector_editor=True, csrf_exempt=False
    ).urls
    match = next(m for p in patterns if (m := p.resolve("connectors/available/")) is not None)
    assert (match.url_name, match.kwargs) == ("connectors_available", {})


def test_the_editor_needs_connectors() -> None:
    with pytest.raises(ImproperlyConfigured, match="connector_editor"):
        AGUIServer(ToolRegistry(), model=_IDLE, connector_editor=True, csrf_exempt=False)


def test_a_mount_takes_one_callback_origin_and_defaults_to_none() -> None:
    assert _mount().callback_origin is None
    mount = ConnectorMount(
        TenantConnectorPolicy(), MemoryStore(), FakeFlow(), callback_origin="https://a.example:8443"
    )
    assert mount.callback_origin == "https://a.example:8443"


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "",
        "a.example",
        "//a.example",
        "ftp://a.example",
        "https://",
        "https://a.example/",
        "https://a.example/path",
        "https://a.example?q=1",
        "https://a.example#f",
        "https://user@a.example",
        "https://a.example:abc",
        "https://a.example:99999",
    ],
)
def test_a_callback_origin_that_is_not_one_origin_is_refused(origin: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="callback_origin"):
        ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow(), callback_origin=origin)


def _cross_site_json_write(view: Any) -> Any:
    request = RequestFactory().post(
        "/s/", data="{}", content_type="application/json", HTTP_ORIGIN="https://evil.example"
    )
    return CsrfViewMiddleware(lambda r: None).process_view(request, view, (), {})


def test_an_unstated_mount_checks_the_editor_and_authorize_writes() -> None:
    routes = _routes(connectors=_mount(), connector_editor=True)
    for name in ("connectors", "connector", "connector_test", "connector_authorize"):
        assert routes[name].callback.csrf_exempt is False
        assert _cross_site_json_write(routes[name].callback).status_code == 403
    assert routes["tools"].callback.csrf_exempt is True


def test_an_explicit_exempt_mount_exempts_the_editor() -> None:
    routes = _routes(connectors=_mount(), connector_editor=True, csrf_exempt=True)
    assert routes["connectors"].callback.csrf_exempt is True


def test_a_change_outside_a_run_announces_nothing() -> None:
    announce_connector_changed(TenantConnector, TenantConnector(name="x"))
    assert INVALIDATION_SINK.get() is None


def test_only_a_connector_change_is_announced() -> None:
    sink: list[Any] = []
    token = INVALIDATION_SINK.set(sink)
    try:
        announce_connector_changed(object, object())
    finally:
        INVALIDATION_SINK.reset(token)
    assert sink == []


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("commits", [True, False])
def test_a_save_and_a_delete_are_announced_once_committed(commits: bool) -> None:
    _routes(connectors=_mount(), csrf_exempt=False)
    acme = Tenant.objects.create(name="acme")
    sink: list[Any] = []
    token = INVALIDATION_SINK.set(sink)
    try:
        with contextlib.suppress(RuntimeError), transaction.atomic():
            row = connector(acme, "Linear")
            pk = str(row.pk)
            row.delete()
            if not commits:
                raise RuntimeError
    finally:
        INVALIDATION_SINK.reset(token)
    if not commits:
        assert sink == []
        return
    assert [(event.name, event.value) for event in sink] == [
        (CONNECTORS_CHANGED_EVENT_NAME, {"id": pk, "name": "Linear"}),
        (CONNECTORS_CHANGED_EVENT_NAME, {"id": pk, "name": "Linear"}),
    ]


def test_views_are_off_and_allow_no_domains_by_default() -> None:
    mount = _mount()
    assert (mount.views, mount.view_connect_domains(RequestFactory().get("/"), None)) == (False, [])
