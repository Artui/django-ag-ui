from __future__ import annotations

import json
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django_spec_agents.connectors import ApprovedTool, snapshot_tool
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.connectors import (
    ConnectorAuthorizationView,
    ConnectorEditorView,
    ConnectorListView,
    ConnectorMount,
)
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.connectors.test_connector_call_recheck import _nothing, _Policy, _run
from tests.skillapp.models import Member, Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)

_WHY = "Your plan no longer includes this connector."


class _Reasoned(_Policy):
    """A reason by connector name, read from the database, which raises on the event loop."""

    def __init__(self, **reasons: str) -> None:
        super().__init__()
        self.reasons = reasons
        self.asked: list[str] = []

    def unavailable_reason(self, request: Any, connector: Any) -> str | None:
        Member.objects.get(user=request.user)
        self.asked.append(connector.name)
        return self.reasons.get(connector.name)


class _Flow(FakeFlow):
    def __init__(self) -> None:
        super().__init__()
        self.steps: list[str] = []

    async def begin(self, request: Any, connector: Any) -> str | None:
        self.steps.append("begin")
        return await super().begin(request, connector)

    async def complete(self, request: Any, connector: Any) -> Any:
        self.steps.append("complete")
        return await super().complete(request, connector)


class _SignedIn(MemoryStore):
    async def get(self, connector: Any, user: Any) -> str:
        return "token"


def _mount(policy: Any, store: MemoryStore | None = None, flow: FakeFlow | None = None) -> Any:
    return ConnectorMount(policy, store or _SignedIn(), flow or _Flow())


def _editor(
    mount: ConnectorMount,
    user: Any,
    method: str = "get",
    body: Any = None,
    connector_id: str | None = None,
    action: str | None = None,
) -> Any:
    view = ConnectorEditorView(mount, csrf_exempt=False)
    return async_to_sync(view)(request_as(user, method, body), connector_id, action)


def _authorize(
    mount: ConnectorMount,
    user: Any,
    connector_id: str,
    method: str = "get",
    *,
    callback: bool = False,
) -> Any:
    view = ConnectorAuthorizationView(mount, callback=callback, csrf_exempt=False)
    body = {} if method == "post" else None
    return async_to_sync(view)(request_as(user, method, body), connector_id)


def _rows(response: Any) -> dict[str, dict[str, Any]]:
    return {row["name"]: row for row in json.loads(response.content)["connectors"]}


def _ann() -> tuple[Any, Tenant]:
    acme = Tenant.objects.create(name="acme")
    return member("ann", acme), acme


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The connectors whose server the editor was asked to list."""
    listed: list[str] = []

    async def tools(row: Any, credential: Any, **kwargs: Any) -> list[ToolDefinition]:
        listed.append(row.name)
        return [ToolDefinition(name="search", parameters_json_schema={"type": "object"})]

    monkeypatch.setattr("django_ag_ui.connectors.connector_editor_view.list_server_tools", tools)
    return listed


def test_the_editors_list_carries_the_reason_only_where_there_is_one() -> None:
    ann, acme = _ann()
    connector(acme, "Linear", ann)
    connector(acme, "Docs", ann)
    rows = _rows(_editor(_mount(_Reasoned(Linear=_WHY)), ann))
    assert rows["Linear"]["unavailableReason"] == _WHY
    assert "unavailableReason" not in rows["Docs"]


def test_the_members_list_carries_the_reason_on_both_kinds_of_row() -> None:
    ann, acme = _ann()
    connector(acme, "Linear", ann)
    connector(acme, "Docs", ann)
    connector(acme, "Team Docs")
    connector(acme, "Team Wiki")
    policy = _Reasoned(**{"Linear": _WHY, "Team Docs": "Ask your admin."})
    view = ConnectorListView(_mount(policy), csrf_exempt=False)
    rows = _rows(async_to_sync(view)(request_as(ann, "get")))
    assert (rows["Linear"]["editable"], rows["Linear"]["unavailableReason"]) == (True, _WHY)
    assert rows["Team Docs"]["editable"] is False
    assert rows["Team Docs"]["unavailableReason"] == "Ask your admin."
    assert "unavailableReason" not in rows["Docs"]
    assert "unavailableReason" not in rows["Team Wiki"]


def test_the_answer_to_a_write_carries_the_reason() -> None:
    ann, _ = _ann()
    mount = _mount(_Reasoned(Linear=_WHY))
    created = _editor(
        mount, ann, "post", {"name": "Linear", "url": "https://mcp.linear.example/mcp"}
    )
    assert created.status_code == 201
    assert json.loads(created.content)["unavailableReason"] == _WHY


@pytest.mark.parametrize("why", [_WHY, ""])
def test_the_test_is_refused_with_the_reason_and_the_server_is_not_asked(
    server: list[str], why: str
) -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann)
    mount = _mount(_Reasoned(Linear=why))
    response = _editor(mount, ann, "post", {}, str(mine.pk), "test")
    assert response.status_code == 409
    assert json.loads(response.content) == {"error": why}
    assert server == []
    assert _rows(_editor(mount, ann))["Linear"]["unavailableReason"] == why


@pytest.mark.parametrize("why", [_WHY, ""])
@pytest.mark.parametrize("method", ["get", "post"])
def test_connecting_is_refused_with_the_reason(method: str, why: str) -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann)
    store, flow = MemoryStore(), _Flow()
    mount = _mount(_Reasoned(Linear=why), store, flow)
    response = _authorize(mount, ann, str(mine.pk), method)
    assert response.status_code == 409
    assert json.loads(response.content) == {"error": why}
    assert response.headers["Cross-Origin-Opener-Policy"] == "unsafe-none"
    assert (flow.steps, store.held) == ([], {})


def test_a_sign_in_already_under_way_completes() -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann)
    store = MemoryStore()
    mount = _mount(_Reasoned(Linear=_WHY), store)
    assert _authorize(mount, ann, str(mine.pk), callback=True).status_code == 200
    assert store.held == {(mine.pk, ann.pk): f"token-for-{mine.pk}"}


@pytest.mark.parametrize("why", [_WHY, ""])
def test_turning_on_is_refused_with_the_reason_and_nothing_is_saved(why: str) -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann, enabled=False)
    mount = _mount(_Reasoned(Linear=why))
    response = _editor(mount, ann, "patch", {"enabled": True}, str(mine.pk))
    assert response.status_code == 409
    assert json.loads(response.content) == {"error": why}
    assert not TenantConnector.objects.get(pk=mine.pk).enabled


def test_turning_off_is_not_refused() -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann)
    response = _editor(
        _mount(_Reasoned(Linear=_WHY)), ann, "patch", {"enabled": False}, str(mine.pk)
    )
    assert response.status_code == 200
    assert json.loads(response.content)["unavailableReason"] == _WHY
    assert not TenantConnector.objects.get(pk=mine.pk).enabled


def test_turning_on_a_connector_without_a_reason_is_not_refused() -> None:
    ann, acme = _ann()
    mine = connector(acme, "Docs", ann, enabled=False)
    response = _editor(
        _mount(_Reasoned(Linear=_WHY)), ann, "patch", {"enabled": True}, str(mine.pk)
    )
    assert response.status_code == 200
    assert TenantConnector.objects.get(pk=mine.pk).enabled


def test_a_patch_that_says_neither_on_nor_off_is_still_a_400() -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann)
    response = _editor(
        _mount(_Reasoned(Linear=_WHY)), ann, "patch", {"enabled": "yes"}, str(mine.pk)
    )
    assert response.status_code == 400


def test_removing_and_signing_out_are_not_refused() -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann)
    store = MemoryStore()
    store.held[(mine.pk, ann.pk)] = "token"
    mount = _mount(_Reasoned(Linear=_WHY), store)
    assert _authorize(mount, ann, str(mine.pk), "delete").status_code == 204
    assert store.held == {}
    assert _editor(mount, ann, "delete", {}, str(mine.pk)).status_code == 204
    assert not TenantConnector.objects.exists()


_HASH = snapshot_tool(
    ToolDefinition(name="search", parameters_json_schema={"type": "object"})
).schema_hash


def _choice(**extra: Any) -> dict[str, Any]:
    return {"name": "search", "schemaHash": _HASH, "allowed": True, "alwaysAllowed": False, **extra}


def _stored(pk: Any) -> tuple[Any, ...]:
    row = TenantConnector.objects.get(pk=pk)
    return (row.name, row.approved_tools, row.allowed_tools, row.always_allowed_tools)


def _reviewed(acme: Tenant, owner: Any) -> TenantConnector:
    """Linear with `search` and `write` approved, allowed and always allowed."""
    mine = connector(acme, "Linear", owner)
    mine.set_approved_tools([ApprovedTool("search", _HASH), ApprovedTool("write", _HASH)])
    mine.allowed_tools = mine.always_allowed_tools = ["search", "write"]
    mine.save()
    return mine


@pytest.mark.parametrize("why", [_WHY, ""])
@pytest.mark.parametrize(
    "added",
    [{"alwaysAllowed": True}, {"viewUri": "ui://linear/search"}, {"appOnly": True}],
    ids=["a yes", "a view", "a tool for a view"],
)
def test_a_save_that_would_list_the_server_is_refused_with_the_reason(
    server: list[str], added: dict[str, Any], why: str
) -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann)
    before = _stored(mine.pk)
    body = {"name": "Renamed", "tools": [_choice(**added)]}
    response = _editor(_mount(_Reasoned(Linear=why)), ann, "put", body, str(mine.pk))
    assert (response.status_code, json.loads(response.content)) == (409, {"error": why})
    assert server == []
    assert _stored(mine.pk) == before


@pytest.mark.parametrize(
    "kept",
    [[], [_choice()], [_choice(alwaysAllowed=True)]],
    ids=["every tool", "a tool and a yes", "a tool, keeping a standing yes"],
)
def test_a_save_that_only_takes_away_or_renames_is_not_refused(
    server: list[str], kept: list[dict[str, Any]]
) -> None:
    ann, acme = _ann()
    mine = _reviewed(acme, ann)
    body = {"name": "Renamed", "tools": kept}
    mount = _mount(_Reasoned(Linear=_WHY, Renamed=_WHY))
    response = _editor(mount, ann, "put", body, str(mine.pk))
    assert response.status_code == 200
    assert json.loads(response.content)["unavailableReason"] == _WHY
    assert server == []
    name, _, allowed, always = _stored(mine.pk)
    assert (name, allowed) == ("Renamed", [tool["name"] for tool in kept])
    assert always == [tool["name"] for tool in kept if tool["alwaysAllowed"]]


def test_taking_away_is_refused_where_the_save_echoes_a_view(server: list[str]) -> None:
    ann, acme = _ann()
    mine = _reviewed(acme, ann)
    before = _stored(mine.pk)
    body = {"name": "Linear", "tools": [_choice(viewUri=None)]}
    response = _editor(_mount(_Reasoned(Linear=_WHY)), ann, "put", body, str(mine.pk))
    assert (response.status_code, json.loads(response.content)) == (409, {"error": _WHY})
    assert server == []
    assert _stored(mine.pk) == before


def test_a_save_that_lists_the_server_is_not_refused_without_a_reason(server: list[str]) -> None:
    ann, acme = _ann()
    mine = connector(acme, "Docs", ann)
    body = {"name": "Docs", "tools": [_choice(alwaysAllowed=True)]}
    response = _editor(_mount(_Reasoned(Linear=_WHY)), ann, "put", body, str(mine.pk))
    assert response.status_code == 200
    assert server == ["Docs"]
    assert _stored(mine.pk)[3] == ["search"]


_REQUESTS = [
    ("editor", "post", {}, "test"),
    ("editor", "patch", {"enabled": True}, None),
    ("authorize", "get", None, None),
    ("authorize", "post", None, None),
]


@pytest.mark.parametrize(("route", "method", "body", "action"), _REQUESTS)
def test_an_unseen_connector_answers_as_an_unknown_one(
    server: list[str], route: str, method: str, body: Any, action: str | None
) -> None:
    ann, _ = _ann()
    unseen = connector(Tenant.objects.create(name="other"), "Elsewhere")
    policy = _Reasoned(Elsewhere=_WHY)
    mount = _mount(policy)
    answers = []
    for connector_id in (str(unseen.pk), "999999"):
        if route == "editor":
            response = _editor(mount, ann, method, body, connector_id, action)
        else:
            response = _authorize(mount, ann, connector_id, method)
        answers.append((response.status_code, response.content))
    assert answers[0] == answers[1] == (404, b'{"error": "not found"}')
    assert policy.asked == []


@pytest.mark.parametrize(("route", "method", "body", "action"), _REQUESTS)
def test_a_caller_the_route_already_refuses_is_told_no_reason(
    server: list[str], route: str, method: str, body: Any, action: str | None
) -> None:
    ann, acme = _ann()
    team = connector(acme, "Team Docs", shared_credential=True)
    policy = _Reasoned(**{"Team Docs": _WHY})
    mount = _mount(policy)
    if route == "editor":
        response = _editor(mount, ann, method, body, str(team.pk), action)
    else:
        response = _authorize(mount, ann, str(team.pk), method)
    assert response.status_code == (404 if route == "editor" else 403)
    assert _WHY.encode() not in response.content
    assert policy.asked == []


def test_a_policy_without_the_method_is_not_asked() -> None:
    ann, acme = _ann()
    mine = connector(acme, "Linear", ann, enabled=False)
    mount = _mount(TenantConnectorPolicy())
    assert _editor(mount, ann, "patch", {"enabled": True}, str(mine.pk)).status_code == 200
    assert _authorize(mount, ann, str(mine.pk)).status_code == 302
    assert "unavailableReason" not in _rows(_editor(mount, ann))["Linear"]


async def test_a_run_leaves_out_a_connector_with_a_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offered: list[list[str]] = []
    await _run(monkeypatch, _Reasoned(Linear=_WHY), offered=offered)
    assert offered == [["docs__search"]]


async def test_a_reason_given_during_a_run_refuses_the_next_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _Reasoned()
    offered: list[list[str]] = []
    results, sent = await _run(
        monkeypatch,
        policy,
        ("linear__search", _nothing),
        ("linear__search", lambda: policy.reasons.update(Linear=_WHY)),
        ("docs__search", _nothing),
        offered=offered,
    )
    assert offered[0] == ["docs__search", "linear__search"]
    assert results[0] == "found q in Linear"
    assert "the user may no longer use it" in results[1]
    assert _WHY not in results[1]
    assert results[2] == "found q in Docs"
    assert sent == ["Linear", "Docs"]
