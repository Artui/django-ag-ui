from __future__ import annotations

import contextlib
from typing import Any

import pytest
from django.db import transaction
from django.test import RequestFactory
from django_service_specs import (
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)
from django_spec_agents import DESTRUCTIVE_METADATA_KEY, ToolGuard, ToolGuardConfig
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_mcp import MCPServer
from django_spec_mcp.protocol.types.json_rpc_error import JsonRpcError

from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.routines.utils import announce_routine_written, grantable_tool_defs
from tests.routineapp.people import person, routine


def _send(data: Any = None) -> Any:
    """Send an email."""
    return data


def _read(data: Any = None) -> Any:
    """Read the inbox."""
    return data


def _specs() -> dict[str, Any]:
    reads = Parameters.of(Parameter("to", "string", required=True))
    return {
        "send_email": ServiceSpec(service=_send, reads=reads, permissions=[Unrestricted()]),
        "read_inbox": SelectorSpec(
            kind=SelectorKind.RETRIEVE, selector=_read, permissions=[Unrestricted()]
        ),
        "create_routine": SelectorSpec(
            kind=SelectorKind.RETRIEVE, selector=_read, permissions=[Unrestricted()]
        ),
    }


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry, name="send_email")
    def send_email(to: str) -> str:
        return to

    return registry


def _guard() -> ToolGuard:
    return ToolGuard(ToolRegistry(), config=ToolGuardConfig(exempt=frozenset()))


def _request() -> Any:
    request = RequestFactory().get("/")
    request.user = None
    return request


def test_specs_are_grantable_a_service_as_destructive_and_a_selector_not() -> None:
    defs = grantable_tool_defs(ToolRegistry(), _request(), service_specs=_specs())
    assert [(d.name, _guard().requires_approval(d)) for d in defs] == [
        ("send_email", True),
        ("read_inbox", False),
    ]


def test_the_registry_wins_a_name_another_source_also_offers() -> None:
    defs = grantable_tool_defs(_registry(), _request(), service_specs=_specs())
    assert [d.name for d in defs] == ["send_email", "read_inbox"]
    assert _guard().requires_approval(defs[0]) is False


@pytest.mark.django_db
def test_a_bridged_mcp_servers_tools_are_grantable_as_the_bridge_marks_them() -> None:
    server = MCPServer(name="mail")
    reads = Parameters.of(Parameter("to", "string", required=True))
    server.register_tool(
        ServiceSpec(service=_send, reads=reads, permissions=[Unrestricted()], atomic=False),
        name="send_email",
        description="Send.",
    )
    server.register_tool(
        SelectorSpec(kind=SelectorKind.RETRIEVE, selector=_read, permissions=[Unrestricted()]),
        name="read_inbox",
        description="Read.",
    )
    request = _request()
    request.user = person("ann")
    defs = grantable_tool_defs(ToolRegistry(), request, mcp_server=server)
    by_name = {d.name: d for d in defs}
    assert (by_name["send_email"].metadata or {}).get(DESTRUCTIVE_METADATA_KEY) is True
    assert by_name["read_inbox"].metadata is None


class _PagedServer:
    """Two pages of ``tools/list``, the shape django-spec-mcp's ``list_tools`` returns."""

    def list_tools(self, cursor: str | None, **kwargs: Any) -> dict[str, Any]:
        if cursor is None:
            tool_a = {"name": "a", "inputSchema": {}, "annotations": {"readOnlyHint": False}}
            return {"tools": [tool_a], "nextCursor": "2"}
        tool_b = {"name": "b", "inputSchema": {}, "annotations": {"destructiveHint": False}}
        return {"tools": [tool_b, {"name": "c", "inputSchema": {}}]}


class _BrokenServer:
    def list_tools(self, cursor: str | None, **kwargs: Any) -> JsonRpcError:
        return JsonRpcError(code=-32603, message="boom")


def test_every_page_of_the_mcp_listing_is_read() -> None:
    defs = grantable_tool_defs(ToolRegistry(), _request(), mcp_server=_PagedServer())
    assert [(d.name, d.metadata) for d in defs] == [
        ("a", {DESTRUCTIVE_METADATA_KEY: True}),
        ("b", None),
        ("c", None),
    ]
    assert [_guard().requires_approval(d) for d in defs] == [True, False, False]


def test_a_failed_mcp_listing_raises() -> None:
    with pytest.raises(RuntimeError, match="boom"):
        grantable_tool_defs(ToolRegistry(), _request(), mcp_server=_BrokenServer())


@pytest.mark.django_db
def test_a_write_off_any_run_announces_nothing() -> None:
    announce_routine_written(routine(person("ann")))
    assert INVALIDATION_SINK.get() is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("commits", [True, False])
def test_a_write_is_announced_only_once_its_transaction_commits(commits: bool) -> None:
    sink: list = []
    token = INVALIDATION_SINK.set(sink)
    try:
        with contextlib.suppress(RuntimeError), transaction.atomic():
            made = routine(person("ann"))
            announce_routine_written(made)
            assert sink == []
            if not commits:
                raise RuntimeError
    finally:
        INVALIDATION_SINK.reset(token)
    keys = {"keys": ["routines", f"routines/{made.pk}"], "reason": "routine_saved"}
    assert [event.value for event in sink] == ([keys] if commits else [])
