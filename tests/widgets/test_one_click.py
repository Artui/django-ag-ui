from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import Parameter, Parameters, PermissionCheck, ServiceSpec
from django_spec_agents.connectors import ConnectorLimits, ConnectorToolset, snapshot_tool
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.connectors import ConnectorMount
from django_ag_ui.widgets import WidgetMount
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.skillapp.models import Tenant
from tests.skillapp.people import member
from tests.widgetapp.models import Widget, WidgetPin
from tests.widgetapp.people import PAYS, Orders, acts, person, read, saved, send, serve

pytestmark = pytest.mark.django_db(transaction=True)
MOUNT = {"actions": {"mark_paid": PAYS, "archive": PAYS}, "one_click": ["mark_paid"]}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


async def _click(server: Any, user: Any, widget: Any, name: str = "mark_paid") -> Any:
    """The answer to a first post, which carries no consent."""
    click = {
        "name": name,
        "surfaceId": "orders",
        "sourceComponentId": "pay",
        "timestamp": "2026-12-15T09:00:00Z",
        "context": {"order": 7, "other": 8},
    }
    path = f"widgets/{widget.pk}/actions/"
    return read(await send(server, user, "post", path, click), "actioned")


async def test_a_button_the_host_named_runs_its_tool_on_the_first_post() -> None:
    ana, orders = await person("ana"), Orders()
    widget = await saved(ana, actions=acts(mark_paid=PAYS, archive=PAYS))

    answer = await _click(serve(orders, mount=MOUNT), ana, widget)

    assert answer == {"status": "ok"}
    assert orders.written == [("ana", 7, "paid")]


async def test_the_audit_line_says_the_host_answered_for_the_viewer() -> None:
    ana, lines = await person("ana"), []
    server = serve(mount=MOUNT, audit_logger=SimpleNamespace(record=lines.append))

    await _click(server, ana, await saved(ana, actions=acts(mark_paid=PAYS)))

    assert [(line.tool_name, line.answered_by) for line in lines] == [("set_status", "host")]


async def test_every_other_button_still_asks() -> None:
    ana, orders = await person("ana"), Orders()
    widget = await saved(ana, actions=acts(mark_paid=PAYS, archive=PAYS))

    other = await _click(serve(orders, mount=MOUNT), ana, widget, "archive")
    withdrawn = await _click(serve(orders, mount=MOUNT | {"one_click": ()}), ana, widget)

    assert (other["status"], withdrawn["status"]) == ("consent", "consent")
    assert orders.written == []


@pytest.mark.parametrize("held_as", ["named", "destructive"])
async def test_a_button_the_host_named_runs_a_tool_the_tool_guard_holds(held_as: str) -> None:
    ana, orders = await person("ana"), Orders()
    held = frozenset({"set_status"} if held_as == "named" else ())
    guard = ToolGuardConfig(enabled=True, exempt=frozenset(), require_approval=held)
    if held_as == "destructive":
        orders.toolset.tools["set_status"].metadata = {"annotations": {"readOnlyHint": False}}
    server = serve(orders, mount=MOUNT, config=build_ag_ui_config(tool_guard=guard))
    widget = await saved(ana, actions=acts(mark_paid=PAYS, archive=PAYS))

    answer = await _click(server, ana, widget)

    assert answer == {"status": "ok"}
    assert orders.written == [("ana", 7, "paid")]


@pytest.mark.parametrize(
    ("stored", "hosts"),
    [
        (replace(PAYS, fixed={"status": "open"}), PAYS),
        (replace(PAYS, context={"order": "/other"}), PAYS),
        (replace(PAYS, tool="log_status"), PAYS),
        (
            replace(PAYS, fixed={"status": "paid", "order": 1}, context={}),
            replace(PAYS, fixed={"status": "paid", "order": True}, context={}),
        ),
    ],
)
async def test_a_widget_that_holds_another_binding_under_the_name_still_asks(
    stored: ActionBinding, hosts: ActionBinding
) -> None:
    ana, orders = await person("ana"), Orders()
    orders.toolset.add_function(orders.set_status, name="log_status")
    widget = await saved(ana)
    await Widget.objects.filter(pk=widget.pk).aupdate(actions=acts(mark_paid=stored))
    mount = {"actions": {"mark_paid": hosts}, "one_click": ["mark_paid"]}

    assert (await _click(serve(orders, mount=mount), ana, widget))["status"] == "consent"
    assert orders.written == []


async def test_a_widget_with_no_binding_for_the_name_is_unavailable() -> None:
    ana, orders = await person("ana"), Orders()

    answer = await _click(serve(orders, mount=MOUNT), ana, await saved(ana))

    assert (answer, orders.written) == ({"status": "unavailable"}, [])


class _ClerksOnly(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return principal.username == "clerk"


async def test_a_viewer_without_the_permission_is_refused_on_the_first_post() -> None:
    ana, clerk, paid = await person("ana"), await person("clerk"), []

    def pay(*, order: int) -> dict[str, Any]:
        paid.append(order)
        return {}

    spec = ServiceSpec(
        service=pay,
        reads=Parameters.of(Parameter("order", "integer", required=True)),
        permissions=[_ClerksOnly()],
        atomic=False,
    )
    pays = ActionBinding(tool="pay", toolset="spec-tools", context={"order": "/order"})
    server = serve(
        mount={"actions": {"mark_paid": pays}, "one_click": ["mark_paid"]},
        service_specs={"pay": spec},
    )
    bound = acts(mark_paid=pays)

    assert await _click(server, ana, await saved(ana, actions=bound)) == {"status": "refused"}
    assert paid == []
    assert await _click(server, clerk, await saved(clerk, actions=bound)) == {"status": "ok"}
    assert paid == [7]


@pytest.mark.parametrize("one_click", [[], ["mark_paid"]])
async def test_one_click_covers_a_connectors_tool_the_viewer_never_always_allowed(
    monkeypatch: pytest.MonkeyPatch, one_click: list[str]
) -> None:
    paid: list[int] = []
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    row = await sync_to_async(connector)(acme, "Bank", ann)
    source: FunctionToolset[Any] = FunctionToolset(id="bank")

    @source.tool_plain
    def pay(order: int) -> str:
        paid.append(order)
        return "done"

    connected = ConnectorToolset(
        source,
        connector_id=str(row.pk),
        prefix="bank",
        host="bank.example",
        allowed=frozenset({"pay"}),
        approved=frozenset({snapshot_tool(source.tools["pay"].tool_def)}),
        always_allowed=frozenset(),
        claimed=frozenset(),
        limits=ConnectorLimits(),
    )
    monkeypatch.setattr(
        "django_ag_ui.connectors.run_connectors.connector_toolsets",
        lambda policy, request, store, *, claimed: [connected],
    )
    pays = ActionBinding(tool="bank__pay", toolset="ag_ui-connectors", context={"order": "/order"})
    server = serve(
        mount={"actions": {"mark_paid": pays}, "one_click": one_click},
        connectors=ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow()),
    )

    answer = await _click(server, ann, await saved(ann, actions=acts(mark_paid=pays)))

    assert (answer["status"], paid) == (("ok", [7]) if one_click else ("consent", []))


async def test_a_repeated_post_runs_the_tool_twice() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders, mount=MOUNT), await saved(ana, actions=acts(mark_paid=PAYS))

    await _click(server, ana, widget)
    await _click(server, ana, widget)

    assert orders.written == [("ana", 7, "paid")] * 2


def test_naming_an_action_the_mount_does_not_bind_is_refused_when_it_is_built() -> None:
    with pytest.raises(ImproperlyConfigured, match="'archive'"):
        WidgetMount(
            model=Widget,
            pins=WidgetPin,
            actions={"mark_paid": PAYS},
            action_tools=["set_status"],
            one_click=["mark_paid", "archive"],
        )
