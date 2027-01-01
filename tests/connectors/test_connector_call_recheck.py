from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django_spec_agents.connectors import ConnectorCallAnswer, snapshot_tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets.function import FunctionToolset

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.connectors import ConnectorMount
from django_ag_ui.connectors.run_connectors import RunConnectors
from tests.agent.test_agui_view import _drain
from tests.connectorapp.models import TenantConnector, TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.connectors.test_connector_runs import _frames
from tests.skillapp.models import Member, Tenant
from tests.skillapp.people import member

pytestmark = pytest.mark.django_db(transaction=True)


def search(query: str) -> str:
    """Search the server."""
    return f"found {query}"


_THE_THREE = ("visible", "can_write", "can_always_allow")


class _Policy(TenantConnectorPolicy):
    """Counts `visible`; a test can narrow it, or break a method, in the middle of a run."""

    def __init__(self) -> None:
        self.hidden: set[str] = set()
        self.broken: set[str] = set()
        self.listed = 0

    def _ask_the_directory(self, method: str) -> None:
        if method in self.broken:
            raise RuntimeError("the directory is down")

    def visible(self, request: Any) -> Any:
        self.listed += 1
        self._ask_the_directory("visible")
        return [row for row in super().visible(request) if row.name not in self.hidden]

    def can_write(self, request: Any, connector: Any) -> bool:
        self._ask_the_directory("can_write")
        return super().can_write(request, connector)

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        self._ask_the_directory("can_always_allow")
        return super().can_always_allow(request, connector, tool_name)


class _ByTool(_Policy):
    """Asked about the tool itself, by its stored entry."""

    def can_always_allow_tool(self, request: Any, connector: Any, tool: Any) -> bool:
        return True


class _Rechecking(_Policy):
    """Answers each call itself, reading the database, which raises on the event loop."""

    def __init__(self) -> None:
        super().__init__()
        self.asked: list[tuple[str, str]] = []

    def recheck_call(self, request: Any, connector: Any, tool_name: str) -> ConnectorCallAnswer:
        Member.objects.get(user=request.user)
        self.asked.append((connector.name, tool_name))
        if connector.name in self.hidden:
            return ConnectorCallAnswer.REFUSE
        return ConnectorCallAnswer.GO


def _connectors(store: MemoryStore) -> Any:
    """Ann, with two connectors of her own that she is signed in to and always allows."""
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    approved = snapshot_tool(FunctionToolset([search]).tools["search"].tool_def)
    for name in ("Linear", "Docs"):
        row = connector(acme, name, ann, allowed_tools=["search"], always_allowed_tools=["search"])
        row.set_approved_tools([approved])
        row.save()
        store.held[(row.pk, ann.pk)] = "token"
    return ann


async def _run(
    monkeypatch: pytest.MonkeyPatch,
    policy: _Policy,
    *steps: tuple[str, Callable[[], object]],
    store: MemoryStore | None = None,
    offered: list[list[str]] | None = None,
) -> tuple[list[str], list[str]]:
    """Runs the kernel's own toolsets; gives each call's result and the servers sent a call."""
    sent: list[str] = []

    def server(row: Any, credential: Any) -> tuple[FunctionToolset[Any], None]:
        def search(query: str) -> str:
            """Search the server."""
            sent.append(row.name)
            return f"found {query} in {row.name}"

        return FunctionToolset([search], id=f"server-{row.pk}"), None

    left = iter(enumerate(steps))

    async def stream(messages: list[Any], info: AgentInfo) -> Any:
        if offered is not None:
            offered.append(sorted(tool.name for tool in info.function_tools))
        step = next(left, None)
        if step is None:
            yield "Done."
            return
        index, (name, before) = step
        await sync_to_async(before, thread_sensitive=True)()
        yield {0: DeltaToolCall(name=name, json_args='{"query": "q"}', tool_call_id=f"c{index}")}

    module = importlib.import_module("django_spec_agents.connectors.connector_toolsets")
    monkeypatch.setattr(module, "server_toolset_and_client", server)
    store = store or MemoryStore()
    ann = await sync_to_async(_connectors)(store)
    view = DjangoAGUIView(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream),
        connectors=ConnectorMount(policy, store, FakeFlow()),
        csrf_exempt=False,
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
    frames = _frames(await _drain(await view(request)))
    return [f["content"] for f in frames if f["type"] == "TOOL_CALL_RESULT"], sent


def _nothing() -> None:
    pass


async def test_a_connector_the_policy_hides_during_a_run_is_refused_at_the_next_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _Policy()
    results, sent = await _run(
        monkeypatch,
        policy,
        ("linear__search", _nothing),
        ("linear__search", lambda: policy.hidden.add("Linear")),
        ("docs__search", _nothing),
    )
    assert results[0] == "found q in Linear"
    assert "the user can no longer see it" in results[1]
    assert results[2] == "found q in Docs"
    assert sent == ["Linear", "Docs"]


async def test_a_policy_whose_visible_raises_during_a_run_refuses_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _Policy()
    results, sent = await _run(
        monkeypatch,
        policy,
        ("linear__search", _nothing),
        ("linear__search", lambda: policy.broken.add("visible")),
    )
    assert results[0] == "found q in Linear"
    assert "was not called" in results[1]
    assert sent == ["Linear"]


def _turn_off(store: MemoryStore) -> None:
    TenantConnector.objects.filter(name="Linear").update(enabled=False)


def _remove(store: MemoryStore) -> None:
    TenantConnector.objects.filter(name="Linear").delete()


def _sign_out(store: MemoryStore) -> None:
    store.held.clear()


def _take_back(store: MemoryStore) -> None:
    TenantConnector.objects.filter(name="Linear").update(always_allowed_tools=[])


@pytest.mark.parametrize(
    ("change", "told"),
    [
        (_turn_off, ["it was turned off"]),
        (_remove, ["the user can no longer see it"]),
        (_sign_out, ["it is no longer connected"]),
        # An approval is asked for instead, which ends the run with no result for the call.
        (_take_back, []),
    ],
)
async def test_what_else_changes_during_a_run_stops_the_next_call(
    monkeypatch: pytest.MonkeyPatch, change: Callable[[MemoryStore], None], told: list[str]
) -> None:
    store = MemoryStore()
    results, sent = await _run(
        monkeypatch,
        _Policy(),
        ("linear__search", _nothing),
        ("linear__search", lambda: change(store)),
        store=store,
    )
    assert sent == ["Linear"]
    for result, reason in zip(results[1:], told, strict=True):
        assert reason in result


def _unapprove() -> None:
    """The always-allow stays stored, with no entry left that says what was approved."""
    TenantConnector.objects.filter(name="Linear").update(approved_tools=[])


@pytest.mark.parametrize(
    ("policy", "called"), [(_Policy, ["Linear", "Linear"]), (_ByTool, ["Linear"])]
)
async def test_an_approval_removed_during_a_run_asks_only_a_policy_that_reads_the_tool(
    monkeypatch: pytest.MonkeyPatch, policy: Any, called: list[str]
) -> None:
    """A policy with no `can_always_allow_tool` is not to look as if it had one."""
    _, sent = await _run(
        monkeypatch, policy(), ("linear__search", _nothing), ("linear__search", _unapprove)
    )
    assert sent == called


async def test_a_recheck_call_is_asked_before_each_call_in_place_of_the_three(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _Rechecking()
    results, sent = await _run(
        monkeypatch,
        policy,
        ("linear__search", lambda: policy.broken.update(_THE_THREE)),
        ("docs__search", _nothing),
        ("docs__search", lambda: policy.hidden.add("Docs")),
        ("linear__search", _nothing),
    )
    asked = [(name, "search") for name in ("Linear", "Docs", "Docs", "Linear")]
    assert policy.asked == asked
    assert "the user may no longer use it" in results[2]
    assert sent == ["Linear", "Docs", "Linear"]
    assert policy.listed == 1


async def test_a_policy_without_recheck_call_is_asked_visible_before_each_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    policy = _Policy()
    listed: list[int] = []

    def count() -> None:
        listed.append(policy.listed)

    results, sent = await _run(
        monkeypatch,
        policy,
        ("linear__search", count),
        ("docs__search", count),
        ("linear__search", count),
    )
    assert [*listed, policy.listed] == [1, 2, 3, 4]
    assert sent == ["Linear", "Docs", "Linear"]
    assert results[2] == "found q in Linear"


@pytest.mark.parametrize("policy_class", [_Policy, _Rechecking])
def test_building_a_run_reads_the_connectors_once(policy_class: type[_Policy]) -> None:
    policy = policy_class()
    store = MemoryStore()
    request = RequestFactory().post("/agent/")
    request.user = _connectors(store)
    run = RunConnectors(ConnectorMount(policy, store, FakeFlow()), request, set())
    with CaptureQueriesContext(connection) as queries:
        built, _ = run._resolve()
    table = f'FROM "{TenantConnector._meta.db_table}"'
    assert len(built) == 2
    assert policy.listed == 1
    assert len([query for query in queries if table in query["sql"]]) == 1
