from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser

from django_ag_ui.connectors import ConnectorAuthorizationView, ConnectorMount
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)


def _call(
    user: Any,
    connector_id: str,
    *,
    callback: bool,
    method: str = "get",
    store: MemoryStore | None = None,
    flow: FakeFlow | None = None,
    body: Any = None,
) -> Any:
    mount = ConnectorMount(TenantConnectorPolicy(), store or MemoryStore(), flow or FakeFlow())
    view = ConnectorAuthorizationView(mount, callback=callback, csrf_exempt=False)
    path = f"/agent/connectors/{connector_id}/callback/?code=c&state=s"
    return async_to_sync(view)(request_as(user, method, body, path=path), connector_id)


def test_the_callback_page_posts_only_to_the_mounts_origin() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    store = MemoryStore()
    response = _call(ann, str(mine.pk), callback=True, store=store)
    page = response.content.decode()
    assert response.status_code == 200
    assert '"http://testserver"' in page
    assert "postMessage(" in page
    assert '"*"' not in page and "'*'" not in page
    assert store.held == {(mine.pk, ann.pk): f"token-for-{mine.pk}"}


def test_a_failed_callback_says_so_without_the_error() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    flow = FakeFlow()
    flow.fail = True
    store = MemoryStore()
    response = _call(ann, str(mine.pk), callback=True, store=store, flow=flow)
    page = response.content.decode()
    assert response.status_code == 400
    assert '"ok": false' in page and '"http://testserver"' in page
    assert "secret detail" not in page
    assert store.held == {}


def test_authorize_redirects_to_the_flow() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    response = _call(ann, str(mine.pk), callback=False)
    assert (response.status_code, response["Location"]) == (
        302,
        "https://auth.example/authorize?state=s",
    )


def test_a_member_authorizes_a_team_connector_they_see_but_cannot_write() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    team = connector(acme, "Team Docs")
    store = MemoryStore()
    response = _call(ann, str(team.pk), callback=True, store=store)
    assert response.status_code == 200
    assert (team.pk, ann.pk) in store.held


def test_a_connector_the_caller_cannot_see_is_404() -> None:
    elsewhere = connector(Tenant.objects.create(name="other"), "Elsewhere")
    ann = member("ann", Tenant.objects.create(name="acme"))
    store = MemoryStore()
    response = _call(ann, str(elsewhere.pk), callback=True, store=store)
    assert response.status_code == 404
    assert store.held == {}


def test_a_form_credential_is_posted() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    flow = FakeFlow(redirect=None)
    assert _call(ann, str(mine.pk), callback=False, flow=flow).status_code == 400
    store = MemoryStore()
    response = _call(
        ann, str(mine.pk), callback=False, method="post", store=store, flow=flow, body={"t": 1}
    )
    assert json.loads(response.content) == {"id": str(mine.pk), "authorized": True}
    assert store.held == {(mine.pk, ann.pk): f"token-for-{mine.pk}"}


@pytest.mark.parametrize(("callback", "method"), [(True, "post"), (False, "put")])
def test_other_methods_are_405(callback: bool, method: str) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    response = _call(ann, str(mine.pk), callback=callback, method=method, body={})
    assert response.status_code == 405


def test_an_anonymous_caller_is_401() -> None:
    assert _call(AnonymousUser(), "1", callback=True).status_code == 401
