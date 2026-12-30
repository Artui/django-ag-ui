from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from ag_ui.core import ActivitySnapshotEvent, BaseEvent
from asgiref.sync import sync_to_async
from django.test import RequestFactory
from django_spec_agents.connectors import ConnectorLimits, ConnectorToolset, snapshot_tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.stamp_connector_calls import stamp_connector_calls
from django_ag_ui.connectors import CONNECTOR_FIELD, ConnectorMount
from tests.agent.test_agui_view import _drain
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.connectors.test_connector_runs import _frames
from tests.raise_quoting_a_key import KEY, RAISED, raise_quoting_a_key
from tests.skillapp.models import Member, Tenant
from tests.skillapp.people import member

pytestmark = pytest.mark.django_db(transaction=True)


def _search(query: str) -> str:
    """Search the server."""
    return f"found {query}"


def linear__close(query: str) -> str:
    """Close an issue; the server's own name starts with the connector's prefix."""
    return f"closed {query}"


class _Policy(TenantConnectorPolicy):
    """Allows `_search` alone, reading the database, which raises on the event loop."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        Member.objects.get(user=request.user)
        self.asked.append((connector.name, tool_name))
        return tool_name == "_search"


class _Broken(TenantConnectorPolicy):
    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        raise_quoting_a_key()


def _resolver(always: frozenset[str]) -> Any:
    def connector_toolsets(policy: Any, request: Any, store: Any, *, claimed: Any) -> list[Any]:
        server = FunctionToolset([_search, linear__close], id="server")
        return [
            ConnectorToolset(
                server,
                connector_id=str(row.pk),
                prefix="linear",
                host="linear.example",
                allowed=frozenset(server.tools),
                approved=frozenset(snapshot_tool(tool.tool_def) for tool in server.tools.values()),
                always_allowed=always,
                claimed=frozenset(claimed),
                limits=ConnectorLimits(),
            )
            for row in policy.visible(request)
        ]

    return connector_toolsets


def _model(names: list[str]) -> FunctionModel:
    left = iter(enumerate(names))

    async def stream(messages: list[Any], info: AgentInfo) -> Any:
        step = next(left, None)
        if step is None:
            yield "Done."
            return
        yield {
            0: DeltaToolCall(name=step[1], json_args='{"query": "q"}', tool_call_id=f"c{step[0]}")
        }

    return FunctionModel(stream_function=stream)


async def _run(
    monkeypatch: pytest.MonkeyPatch,
    policy: Any,
    *calls: str,
    team: bool = False,
    admin: bool = False,
    always: frozenset[str] = frozenset(),
    second: str | None = None,
    resolver: Any = None,
) -> list[dict[str, Any]]:
    monkeypatch.setattr(
        "django_ag_ui.connectors.run_connectors.connector_toolsets", resolver or _resolver(always)
    )
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme, admin=admin)
    await sync_to_async(connector)(acme, "Linear", None if team else ann)
    if second is not None:
        await sync_to_async(connector)(acme, second, ann)
    mount = ConnectorMount(policy, MemoryStore(), FakeFlow())
    view = DjangoAGUIView(
        ToolRegistry(), model=_model(list(calls)), connectors=mount, csrf_exempt=False
    )
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "look it up"}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    request = RequestFactory().post("/agent/", data=body, content_type="application/json")
    request.user = ann
    return _frames(await _drain(await view(request)))


def _stamps(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The connector on each call, then on each approval the run ended on."""
    starts = [frame for frame in frames if frame["type"] == "TOOL_CALL_START"]
    finished = next(frame for frame in frames if frame["type"] == "RUN_FINISHED")
    held = (finished.get("outcome") or {}).get("interrupts") or []
    return [item["metadata"][CONNECTOR_FIELD] for item in (*starts, *held)]


async def test_an_editor_the_policy_refuses_is_told_on_the_call_and_its_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = await _run(monkeypatch, _Policy(), "linear__linear__close", team=True, admin=True)
    stamps = _stamps(frames)
    assert [(s["editable"], s.get("canAlwaysAllow")) for s in stamps] == [(True, False)] * 2


async def test_a_caller_who_may_always_allow_the_tool_is_told_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stamps = _stamps(await _run(monkeypatch, _Policy(), "linear___search"))
    assert [(s["editable"], s.get("canAlwaysAllow")) for s in stamps] == [(True, True)] * 2


async def test_a_caller_who_may_not_edit_may_not_always_allow_whatever_the_policy_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _Policy()
    stamps = _stamps(await _run(monkeypatch, policy, "linear___search", team=True))
    assert [(s["editable"], s.get("canAlwaysAllow")) for s in stamps] == [(False, False)] * 2
    assert policy.asked == []


async def test_the_policy_is_asked_once_a_run_for_each_tool_by_the_servers_own_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _Policy()
    calls = ("linear___search", "linear__linear__close", "linear___search")
    always = frozenset({"_search", "linear__close"})
    frames = await _run(monkeypatch, policy, *calls, always=always)
    assert [s.get("canAlwaysAllow") for s in _stamps(frames)] == [True, False, True]
    assert sorted(policy.asked) == [("Linear", "_search"), ("Linear", "linear__close")]


async def test_a_policy_that_raises_leaves_the_key_out_and_the_run_going(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    stamps = _stamps(await _run(monkeypatch, _Broken(), "linear___search"))
    assert len(stamps) == 2
    assert all("canAlwaysAllow" not in stamp for stamp in stamps)
    assert KEY not in caplog.text
    failed = f"could not be read: RuntimeError, ValueError {RAISED}."
    assert {r.getMessage() for r in caplog.records if r.levelname == "ERROR"} == {
        f"Whether {name} of connector Linear may be always allowed {failed}"
        for name in ("_search", "linear__close")
    }


async def test_a_view_names_its_connector_without_the_answer_about_one_tool() -> None:
    named = {"id": "7", "name": "Linear", "host": "linear.example", "editable": True}
    content = {"resourceUri": "ui://v", "serverId": "connector-7"}
    activity = ActivitySnapshotEvent(message_id="m", activity_type="mcp-apps", content=content)

    async def stream() -> AsyncIterator[BaseEvent]:
        yield activity

    calls = {"linear__search": {**named, "canAlwaysAllow": False}}
    (stamped,) = [event async for event in stamp_connector_calls(stream(), calls, {"7": []})]
    assert stamped.content[CONNECTOR_FIELD] == named


async def test_a_connector_that_needs_connect_is_listed_without_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Beside a connector that offers tools, so the run did ask the policy."""
    built = _resolver(frozenset())

    def one_unconnected(policy: Any, request: Any, store: Any, *, claimed: Any) -> list[Any]:
        first, second = built(policy, request, store, claimed=claimed)
        second._unconnected("the user has not connected it")
        monkeypatch.setattr(second, "for_run", _itself(second))
        return [first, second]

    policy = _Policy()
    frames = await _run(
        monkeypatch, policy, "linear___search", second="Wiki", resolver=one_unconnected
    )
    row = next(f for f in frames if f.get("name") == "ag_ui.connectors_need_connect")
    (listed,) = row["value"]["connectors"]
    assert set(listed) == {"id", "name", "host", "editable", "sharedCredential"}
    assert listed["name"] == "Wiki"
    assert {name for name, _ in policy.asked} == {"Linear"}


def _itself(toolset: Any) -> Any:
    async def for_run(ctx: Any) -> Any:
        return toolset

    return for_run
