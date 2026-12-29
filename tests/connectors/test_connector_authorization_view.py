from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser
from django.middleware.security import SecurityMiddleware
from django.test import override_settings

from django_ag_ui.connectors import ConnectorAuthorizationView, ConnectorMount
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.raise_quoting_a_key import KEY, RAISED, raise_quoting_a_key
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
    callback_origin: str | None = None,
) -> Any:
    mount = ConnectorMount(
        TenantConnectorPolicy(),
        store or MemoryStore(),
        flow or FakeFlow(),
        callback_origin=callback_origin,
    )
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


def test_a_failed_callback_logs_the_error_types_and_where_it_was_raised_and_no_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    flow = FakeFlow()

    async def complete(request: Any, found: Any) -> Any:
        raise_quoting_a_key()

    monkeypatch.setattr(flow, "complete", complete)
    with caplog.at_level(logging.ERROR, logger="django_ag_ui.connectors"):
        response = _call(ann, str(mine.pk), callback=True, flow=flow)
    assert response.status_code == 400
    assert '"ok": false' in response.content.decode()
    assert KEY not in response.content.decode()
    assert KEY not in caplog.text
    [record] = [r for r in caplog.records if r.name == "django_ag_ui.connectors"]
    assert record.getMessage() == (
        f"Connector {mine.pk} callback failed: RuntimeError, ValueError {RAISED}."
    )
    assert record.exc_info is None


@pytest.mark.parametrize("fail", [False, True])
def test_the_callback_page_posts_to_the_mounts_configured_origin(fail: bool) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    flow = FakeFlow()
    flow.fail = fail
    origin = "https://app.example:8443"
    response = _call(ann, str(mine.pk), callback=True, flow=flow, callback_origin=origin)
    page = response.content.decode()
    assert f'window.opener.postMessage(message, "{origin}");' in page
    assert "testserver" not in page


@pytest.mark.parametrize("fail", [False, True])
def test_the_callback_page_posts_one_message_to_its_opener_and_on_the_channel(fail: bool) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    flow = FakeFlow()
    flow.fail = fail
    page = _call(ann, str(mine.pk), callback=True, flow=flow).content.decode()
    script = page.partition("<script>")[2].partition("</script>")[0].strip().splitlines()
    ok = "false" if fail else "true"
    assert script == [
        f'const message = {{"type": "ag_ui.connector_authorized", "id": "{mine.pk}", "ok": {ok}}};',
        "if (window.BroadcastChannel) "
        '{ new BroadcastChannel("ag_ui.connector_authorized").postMessage(message); }',
        'if (window.opener) { window.opener.postMessage(message, "http://testserver"); }',
        "window.close();",
    ]


@pytest.mark.parametrize(
    ("callback", "fail", "status"),
    [(False, False, 302), (True, False, 200), (True, True, 400)],
)
def test_the_popups_answers_keep_their_opener_under_the_security_middleware(
    callback: bool, fail: bool, status: int
) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    flow = FakeFlow()
    flow.fail = fail
    answer = _call(ann, str(mine.pk), callback=callback, flow=flow)
    assert answer.status_code == status
    with override_settings(SECURE_CROSS_ORIGIN_OPENER_POLICY="same-origin"):
        response = SecurityMiddleware(lambda _: answer)(request_as(ann, "get", None))
    assert response["Cross-Origin-Opener-Policy"] == "unsafe-none"


@pytest.mark.parametrize("callback", [False, True])
@pytest.mark.parametrize("status", [401, 403, 404, 405])
def test_a_refusal_in_the_popup_keeps_its_opener_too(callback: bool, status: int) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    team = connector(acme, "Team Docs", shared_credential=True)
    user = AnonymousUser() if status == 401 else ann
    pk = "999999" if status == 404 else str(team.pk)
    method = "put" if status == 405 else "get"
    response = _call(user, pk, callback=callback, method=method)
    assert response.status_code == status
    assert response["Cross-Origin-Opener-Policy"] == "unsafe-none"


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


@pytest.mark.parametrize(("callback", "method"), [(True, "post"), (True, "delete"), (False, "put")])
def test_other_methods_are_405(callback: bool, method: str) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    mine = connector(acme, "Linear", ann)
    response = _call(ann, str(mine.pk), callback=callback, method=method, body={})
    assert response.status_code == 405


def test_an_anonymous_caller_is_401() -> None:
    assert _call(AnonymousUser(), "1", callback=True).status_code == 401


def test_delete_signs_the_caller_out_of_a_team_connector() -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    bob = member("bob", acme)
    team = connector(acme, "Team Docs")
    store = MemoryStore()
    store.held = {(team.pk, ann.pk): "a", (team.pk, bob.pk): "b"}
    response = _call(ann, str(team.pk), callback=False, method="delete", store=store)
    assert response.status_code == 204
    assert store.held == {(team.pk, bob.pk): "b"}
    assert TenantConnector.objects.filter(pk=team.pk).exists()


@pytest.mark.parametrize(
    ("callback", "method"), [(False, "get"), (False, "post"), (False, "delete"), (True, "get")]
)
def test_a_member_is_403_on_a_shared_credential(callback: bool, method: str) -> None:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    team = connector(acme, "Team Docs", shared_credential=True)
    store = MemoryStore()
    store.held[(team.pk, None)] = "team-key"
    body = {} if method == "post" else None
    response = _call(ann, str(team.pk), callback=callback, method=method, store=store, body=body)
    assert response.status_code == 403
    assert store.held == {(team.pk, None): "team-key"}


def test_an_editor_connects_and_signs_out_a_shared_credential_under_no_user() -> None:
    acme = Tenant.objects.create(name="acme")
    boss = member("boss", acme, admin=True)
    team = connector(acme, "Team Docs", shared_credential=True)
    store = MemoryStore()
    assert _call(boss, str(team.pk), callback=True, store=store).status_code == 200
    assert store.held == {(team.pk, None): f"token-for-{team.pk}"}
    response = _call(boss, str(team.pk), callback=False, method="delete", store=store)
    assert (response.status_code, store.held) == (204, {})
