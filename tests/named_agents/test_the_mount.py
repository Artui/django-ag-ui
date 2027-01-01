from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.test import RequestFactory

import django_ag_ui
from tests.agentapp.desk import DRAFT, answered, desk_agent, desk_server, rows, send
from tests.agentapp.models import DeskAgent, NamelessAgent, TeamAgent, TeamWork, UnruledAgent
from tests.routineapp.models import TeamRoutine

pytestmark = pytest.mark.django_db


def test_the_routes_a_mount_serves() -> None:
    def routes(**options: Any) -> set[str]:
        return {name for name in desk_server(**options).routes() if name.startswith("named")}

    assert routes() == {"named_agents", "named_agent"}
    assert routes(named_agent_editor=False) == {"named_agents"}
    assert routes(named_agents=None, named_agent_editor=False) == set()


def test_a_mount_without_the_editor_is_read_only(admin: Any) -> None:
    desk_agent("weekly", admin)
    reading = {"named_agent_editor": False}

    body = answered(send(admin, **reading))

    row = body["agents"][0]
    assert (body["canCreate"], row["canWrite"], row["canSetLimits"]) == (False, False, False)
    assert "limits" not in row
    assert "grantable" not in body
    assert send(admin, "post", DRAFT, **reading).status_code == 405


def test_a_method_the_route_does_not_know_is_refused(admin: Any) -> None:
    agent = desk_agent("weekly", admin)

    assert send(admin, "put", DRAFT)["Allow"] == "GET, POST"
    assert send(admin, "get", to=agent)["Allow"] == "PUT, PATCH"
    assert send(admin, "delete", to=agent).status_code == 405


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"named_agents": None}, "needs named_agents="),
        ({"id": None}, "needs id="),
        ({"named_agents": UnruledAgent}, r"UnruledAgent\.agent_policy\(\) must return"),
        ({"named_agents": NamelessAgent}, "NamelessAgent has no field for name, instructions"),
        ({"named_agents": "app.Agent"}, "named_agents"),
        ({"work_items": TeamWork, "inbound_queue": object()}, "named_agents=, work_items="),
        ({"routine_model": TeamRoutine}, "named_agents=, routine_model="),
    ],
)
def test_a_mount_that_could_not_work_is_refused(options: dict[str, Any], message: str) -> None:
    with pytest.raises(ImproperlyConfigured, match=message):
        desk_server(**options)


def test_a_model_the_other_settings_name_too_is_mounted(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "named_agents" in desk_server(named_agents=TeamAgent, routine_model=TeamRoutine).routes()
    monkeypatch.setattr(TeamRoutine, "named_agent_model", classmethod(lambda cls: None))
    assert "named_agents" in desk_server(routine_model=TeamRoutine).routes()


def test_named_agents_without_the_specs_extra_are_refused_naming_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    view = "django_ag_ui.agent.named_agents.named_agent_editor_view"
    monkeypatch.setitem(sys.modules, "django_service_specs", None)
    monkeypatch.delitem(sys.modules, view, raising=False)

    with pytest.raises(ImportError, match=r"named_agents=.*django-ag-ui\[specs\]"):
        desk_server()


def test_the_view_is_exported() -> None:
    """Lazily: ``test_the_package_imports_before_django_has_loaded_its_apps``."""
    view = next(p.callback for p in desk_server().urls[0] if p.name == "named_agents")

    assert type(view) is django_ag_ui.NamedAgentEditorView


def test_the_mounts_own_sign_in_decides(member: Any, editor: Any) -> None:
    desk_agent("weekly", editor)

    assert send(AnonymousUser()).status_code == 401
    assert send(member, authorize=lambda request: False).status_code == 403
    assert rows(AnonymousUser(), require_authenticated=False)["weekly"]["canWrite"] is False
    assert rows(AnonymousUser(), get_user=lambda request: editor)["weekly"]["canWrite"] is True


def test_a_write_that_is_not_json_is_refused(editor: Any) -> None:
    agent = desk_agent("weekly", editor)
    view = next(p for p in desk_server().urls[0] if p.name == "named_agent").callback

    def put(data: str, content_type: str) -> Any:
        request = RequestFactory().put("/", data, content_type=content_type)
        request.user = editor
        return view(request, str(agent.pk))

    answered(put("{}", "text/plain"), 415)
    for malformed in ("{", "\x00", "[" * 100_000):
        assert "field" not in answered(put(malformed, "application/json"), 400)


def test_a_caller_with_no_user_answers_for_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    writes = SimpleNamespace(
        visible=lambda request: DeskAgent.objects.all(),
        can_mention=lambda request, agent: True,
        can_write=lambda request, agent: True,
        sponsor_valid=lambda agent: True,
    )
    monkeypatch.setattr(DeskAgent, "policy", writes)
    agent = desk_agent("weekly")
    server = desk_server(require_authenticated=False)
    view = next(p for p in server.urls[0] if p.name == "named_agent").callback
    body = '{"enabled": true, "answerForIt": true}'

    answered(view(RequestFactory().patch("/", body, "application/json"), str(agent.pk)), 409)


@pytest.mark.parametrize("stated", [None, False, True])
def test_a_write_is_csrf_checked_unless_the_mount_says_not(stated: bool | None) -> None:
    views = [
        pattern.callback
        for pattern in desk_server(csrf_exempt=stated).urls[0]
        if str(pattern.name).startswith("named_agent")
    ]

    assert len(views) == 2
    for view in views:
        request = RequestFactory().post("/", DRAFT, content_type="application/json")
        request._dont_enforce_csrf_checks = False
        refused = CsrfViewMiddleware(lambda _: HttpResponse()).process_view(request, view, (), {})
        assert (refused is None) is (stated is True)
