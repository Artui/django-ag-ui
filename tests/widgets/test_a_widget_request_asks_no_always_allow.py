from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django_spec_agents.connectors import ConnectorLimits, ConnectorToolset, snapshot_tool

from django_ag_ui.connectors import ConnectorMount
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.skillapp.models import Tenant
from tests.skillapp.people import member
from tests.widgetapp.models import Widget
from tests.widgetapp.people import (
    READ,
    TOTAL,
    WITH_BUTTONS,
    Compiler,
    asking,
    chat,
    chatting,
    read,
    send,
    serve,
)
from tests.widgets.test_tool_sources import REFRESHED, FunctionToolset, _look

pytestmark = pytest.mark.django_db(transaction=True)


class _Counting(TenantConnectorPolicy):
    def __init__(self) -> None:
        self.asked: list[str] = []

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        self.asked.append(tool_name)
        return True


def _offered(policy: Any, request: Any, store: Any, *, claimed: Any) -> list[Any]:
    server: FunctionToolset[Any] = FunctionToolset(id="server")
    server.add_function(_look, name="look", metadata=READ)
    app = {"meta": {"ui": {"visibility": ["app"]}}}
    server.add_function(_look, name="redraw", metadata=app)
    return [
        ConnectorToolset(
            server,
            connector_id=str(row.pk),
            prefix="linear",
            host="linear.example",
            allowed=frozenset(server.tools),
            approved=frozenset(snapshot_tool(tool.tool_def) for tool in server.tools.values()),
            always_allowed=frozenset({"look"}),
            claimed=frozenset(claimed),
            limits=ConnectorLimits(),
        )
        for row in policy.visible(request)
    ]


async def test_only_the_run_asks_and_only_about_the_tools_it_offers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A widget's save and refresh list the same tools, and read no answer about them."""
    cache.clear()
    monkeypatch.setattr("django_ag_ui.connectors.run_connectors.connector_toolsets", _offered)
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    await sync_to_async(connector)(acme, "Linear", ann, url="https://linear.example/mcp")
    policy = _Counting()
    server = serve(
        model=chatting(
            ("linear__look", {"a": 30}, "call-1"), ("render_a2ui", WITH_BUTTONS, "draw-1")
        ),
        compiler=Compiler({"/total": TOTAL}).model,
        connectors=ConnectorMount(policy, MemoryStore(), FakeFlow()),
    )

    await chat(server, ann)
    assert policy.asked == ["look"]

    saved = await send(server, ann, "post", "widgets/", asking())
    assert (saved.status_code, policy.asked) == (201, ["look"])
    widget = await Widget.objects.aget()
    refreshed = read(await send(server, ann, "post", f"widgets/{widget.pk}/refresh/"))
    assert (refreshed, policy.asked) == (REFRESHED, ["look"])
