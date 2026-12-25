from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser, User
from django.utils.functional import SimpleLazyObject

from django_ag_ui.connectors import ConnectorEditorView, ConnectorMount
from django_ag_ui.connectors.connector_list_view import ConnectorListView
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)

_BODY = {"name": "Linear", "url": "https://mcp.linear.example/mcp"}
_EDITOR_KEYS = {
    "id",
    "name",
    "url",
    "host",
    "enabled",
    "sharedCredential",
    "authorized",
    "allowedTools",
    "approvedTools",
    "alwaysAllowedTools",
}
_READ_ONLY_KEYS = {
    "id",
    "name",
    "host",
    "enabled",
    "editable",
    "sharedCredential",
    "authorized",
    "tools",
    "appTools",
}


class _Team(TenantConnectorPolicy):
    def new_connector(self, request: Any) -> TenantConnector:
        connector = super().new_connector(request)
        connector.owner = None
        return connector


class _OnlyItsCreator(TenantConnectorPolicy):
    def can_write(self, request: Any, connector: Any) -> bool:
        return connector.created_by_id == request.user.pk


class _SetsCreator(TenantConnectorPolicy):
    def __init__(self, creator: User) -> None:
        self._creator = creator

    def new_connector(self, request: Any) -> TenantConnector:
        connector = super().new_connector(request)
        connector.created_by = self._creator
        return connector


class _Open(TenantConnectorPolicy):
    def __init__(self, tenant: Tenant) -> None:
        self._tenant = tenant

    def can_write(self, request: Any, connector: Any) -> bool:
        return True

    def new_connector(self, request: Any) -> TenantConnector:
        return TenantConnector(tenant=self._tenant)


class _ApiClient:
    """A signed-in principal, as a ``get_user`` may return one, that is no ``User`` row."""

    is_authenticated = True
    pk = 41


def _mount(policy: TenantConnectorPolicy) -> ConnectorMount:
    return ConnectorMount(policy, MemoryStore(), FakeFlow())


def _editor(policy: TenantConnectorPolicy, user: Any, method: str, body: Any = None) -> Any:
    view = ConnectorEditorView(_mount(policy), csrf_exempt=False)
    return async_to_sync(view)(request_as(user, method, body))


def test_a_connector_created_over_http_records_who_connected_it() -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    assert _editor(_Team(), boss, "post", _BODY).status_code == 201
    created = TenantConnector.objects.get()
    assert (created.owner, created.created_by) == (None, boss)


def test_can_write_already_sees_who_is_connecting() -> None:
    ann = member("ann", Tenant.objects.create(name="acme"))
    assert _editor(_OnlyItsCreator(), ann, "post", _BODY).status_code == 201
    assert TenantConnector.objects.get().created_by == ann


def test_a_creator_the_policy_already_set_is_kept() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    bob = member("bob", acme)
    assert _editor(_SetsCreator(bob), ann, "post", _BODY).status_code == 201
    assert TenantConnector.objects.get().created_by == bob


@pytest.mark.parametrize("user", [AnonymousUser(), None], ids=["anonymous", "no-user"])
def test_an_anonymous_create_leaves_the_creator_empty(user: Any) -> None:
    policy = _Open(Tenant.objects.create(name="acme"))
    view = ConnectorEditorView(
        _mount(policy),
        require_authenticated=False,
        get_user=lambda request: user,
        csrf_exempt=False,
    )
    response = async_to_sync(view)(request_as(AnonymousUser(), "post", _BODY))
    assert response.status_code == 201
    assert TenantConnector.objects.get().created_by is None


@pytest.mark.parametrize("user", [_ApiClient(), User(username="svc")], ids=["no-model", "unsaved"])
def test_a_signed_in_caller_who_is_no_user_row_leaves_the_creator_empty(user: Any) -> None:
    policy = _Open(Tenant.objects.create(name="acme"))
    view = ConnectorEditorView(_mount(policy), get_user=lambda request: user, csrf_exempt=False)
    response = async_to_sync(view)(request_as(AnonymousUser(), "post", _BODY))
    assert response.status_code == 201
    assert TenantConnector.objects.get().created_by is None


def test_a_lazy_request_user_is_recorded() -> None:
    boss = member("boss", Tenant.objects.create(name="acme"), admin=True)
    lazy = SimpleLazyObject(lambda: boss)
    assert _editor(_Team(), lazy, "post", _BODY).status_code == 201
    assert TenantConnector.objects.get().created_by == boss


def test_no_answer_says_who_connected_it() -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    bob = member("bob", acme)
    created = _editor(_Team(), boss, "post", _BODY)
    assert TenantConnector.objects.get().created_by == boss
    available = ConnectorListView(_mount(_Team()), csrf_exempt=False)
    (editor_row,) = json.loads(_editor(_Team(), boss, "get").content)["connectors"]
    (editable,) = json.loads(async_to_sync(available)(request_as(boss)).content)["connectors"]
    (read_only,) = json.loads(async_to_sync(available)(request_as(bob)).content)["connectors"]
    assert set(json.loads(created.content)) == _EDITOR_KEYS
    assert set(editor_row) == _EDITOR_KEYS
    assert set(editable) == _EDITOR_KEYS | {"editable"}
    assert set(read_only) == _READ_ONLY_KEYS
