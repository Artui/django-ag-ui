from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.utils import translation
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import ROUTINE_AUTHORING_TOOLS
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_ag_ui import AGUIServer
from tests.routineapp.models import TeamRoutine
from tests.routineapp.people import person

_ALL = sorted(ROUTINE_AUTHORING_TOOLS)
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_LOOK_UP = {"name": "look_up", "summary": "Look up", "description": "Find a user."}


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry)
    def look_up() -> str:
        """Find a user."""
        return "found"

    return registry


def _server(registry: ToolRegistry | None = None, **overrides: Any) -> AGUIServer:
    options: dict[str, Any] = {
        "model": FunctionModel(stream_function=_silent),
        "csrf_exempt": True,
        "id": "helper",
        "routine_model": TeamRoutine,
        "routine_authoring": True,
        **overrides,
    }
    return AGUIServer(_registry() if registry is None else registry, **options)


async def _silent(messages: list, info: AgentInfo) -> Any:
    yield "Done."


def _route(server: AGUIServer, name: str) -> Any:
    return next(p.callback for p in server.urls[0] if p.name == name)


def _catalog(server: AGUIServer, user: Any = None) -> list[dict[str, Any]]:
    return _get(_route(server, "tools"), person("ann") if user is None else user)


def _get(view: Any, user: Any) -> list[dict[str, Any]]:
    request = RequestFactory().get("/tools/")
    request.user = user
    response = view(request)
    assert response.status_code == 200
    return json.loads(response.content)


def _day_titles(entry: dict[str, Any]) -> list[str]:
    options = entry["arguments"]["schedule"]["properties"]["weekdays"]["items"]["oneOf"]
    assert [option["const"] for option in options] == list(range(7))
    return [option["title"] for option in options]


@pytest.mark.django_db
def test_the_tools_route_lists_the_routine_tools_after_the_mounts_own_with_the_day_titles() -> None:
    first, *routines = _catalog(_server())

    assert first == _LOOK_UP
    assert sorted(entry["name"] for entry in routines) == _ALL
    titled = {entry["name"]: _day_titles(entry) for entry in routines if "arguments" in entry}
    assert titled == {"create_routine": _DAYS, "update_routine": _DAYS}


@pytest.mark.django_db
@pytest.mark.parametrize("setting", [{"routine_authoring": False}, {"routine_model": None}])
def test_without_the_setting_the_tools_route_lists_the_mounts_own_tools_alone(
    setting: dict[str, Any],
) -> None:
    assert _catalog(_server(**{"routine_authoring": False, **setting})) == [_LOOK_UP]


@pytest.mark.django_db
def test_the_day_titles_are_in_the_language_of_each_request() -> None:
    view, ann = _route(_server(), "tools"), person("ann")
    with translation.override("fr"):
        french = next(e for e in _get(view, ann) if e["name"] == "create_routine")
    english = next(e for e in _get(view, ann) if e["name"] == "create_routine")

    assert _day_titles(french)[0] == "lundi"
    assert _day_titles(english) == _DAYS


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("anonymous", [True, False])
@pytest.mark.parametrize("on", [True, False])
async def test_the_route_names_the_routine_tools_a_persons_run_is_offered(
    on: bool, anonymous: bool
) -> None:
    offered: list[str] = []

    async def stream_fn(messages: list, info: AgentInfo) -> Any:
        offered.extend(t.name for t in info.function_tools)
        yield "Done."

    server = _server(
        model=FunctionModel(stream_function=stream_fn),
        routine_authoring=on,
        require_authenticated=False,
    )
    user = AnonymousUser() if anonymous else await sync_to_async(person)("ann")
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "Go."}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    run = RequestFactory().post("/", data=json.dumps(body), content_type="application/json")
    run.user = user
    async for _ in (await _route(server, "endpoint")(run)).streaming_content:
        pass

    listed = await sync_to_async(_catalog)(server, user)
    assert sorted(entry["name"] for entry in listed) == sorted(offered)
    assert set(offered) == {"look_up", *(_ALL if on else [])}


@pytest.mark.django_db
def test_a_name_the_catalog_already_has_keeps_its_entry() -> None:
    registry = _registry()
    server = _server(registry)

    @tool(registry, summary="The host's own")
    def create_routine() -> str:
        """A tool registered once the mount was built, which checks the names only then."""
        return "made"

    listed = _catalog(server)
    assert sorted(entry["name"] for entry in listed) == sorted(["look_up", *_ALL])
    [kept] = [entry for entry in listed if entry["name"] == "create_routine"]
    assert kept["summary"] == "The host's own"


@pytest.mark.django_db
def test_a_routine_policy_that_raises_costs_the_routine_tools_and_not_the_catalog(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> Any:
        raise LookupError("the secret of the policy")

    server = _server()
    monkeypatch.setattr(TeamRoutine, "routine_policy", broken)

    with caplog.at_level(logging.ERROR, logger="django_ag_ui.agent"):
        assert _catalog(server) == [_LOOK_UP]
    [logged] = [record.getMessage() for record in caplog.records]
    assert "LookupError" in logged
    assert "secret" not in logged


@pytest.mark.django_db
def test_listing_the_routine_tools_queries_nothing(django_assert_num_queries: Any) -> None:
    server, ann = _server(), person("ann")
    with django_assert_num_queries(0):
        assert len(_catalog(server, ann)) == 5
