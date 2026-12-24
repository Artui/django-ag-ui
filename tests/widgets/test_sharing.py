from __future__ import annotations

import json
from dataclasses import replace
from typing import Any, Literal

import pytest
from django.core.cache import cache
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from pydantic_ai.capabilities import Capability
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.widgets import widgets_view
from django_ag_ui.widgets.widgets_view import WidgetsView
from tests.widgetapp.models import OwnerWidgetPolicy, Widget, WidgetPin
from tests.widgetapp.people import (
    PAYS,
    TOTAL,
    Orders,
    acts,
    person,
    read,
    reads,
    recipe,
    saved,
    send,
    serve,
    shown,
)

pytestmark = pytest.mark.django_db(transaction=True)
BOUND = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
WHOLE = {"data": {"total": 1}, "recipe": BOUND}
SNAPSHOT = {"mode": "snapshot", "recipe": None}
FIXES_ORDER = ActionBinding(
    tool="set_status", toolset="orders", fixed={"order": 7, "status": "paid"}, context={}
)


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


class Spent:
    """The throttle of a caller who has no live save left."""

    def consume(self, request: Any) -> int:
        return 60


async def _move(server: Any, user: Any, widget: Any, scope: Any, **extra: Any) -> Any:
    sent = {"data": json.dumps({"scope": scope}), "content_type": "application/json"} | extra
    return await send(server, user, "patch", f"widgets/{widget.pk}/", **sent)


async def _rows(server: Any, user: Any, query: str = "") -> dict[str, Any]:
    body = read(await send(server, user, "get", f"widgets/{query}"), "list")
    return {row["id"]: row for row in body["widgets"]}


async def _scope(widget: Widget) -> str:
    return (await Widget.objects.aget(pk=widget.pk)).scope


async def test_a_widget_is_shared_and_taken_back_in_place() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    server = serve(orders, mount={"throttle": Spent()})
    widget = await saved(ana, **WHOLE, actions=acts(mark_paid=PAYS))
    assert await _rows(server, bob) == {}

    shared = await _move(server, ana, widget, "shared")

    assert shared.status_code == 200
    assert read(shared, "saved") == {
        "id": str(widget.pk),
        "title": "Orders",
        "scope": "shared",
        "mode": "live",
        "paths": [{"path": "/total", "binding": "bound"}],
        "actions": [
            {"name": "mark_paid", "binding": "bound"},
            {"name": "archive", "binding": "unbound"},
        ],
    }
    assert list(await _rows(server, bob)) == [str(widget.pk)]
    await send(server, bob, "put", f"widgets/{widget.pk}/pin/")

    back = await _move(server, ana, widget, "personal")

    assert (back.status_code, read(back, "saved")["scope"]) == (200, "personal")
    assert await _rows(server, bob) == {}
    open_page = await send(server, bob, "post", f"widgets/{widget.pk}/refresh/")
    assert open_page.status_code == 404
    await _move(server, ana, widget, "shared")
    assert (await _rows(server, bob))[str(widget.pk)]["pinned"]
    assert (await Widget.objects.aget()).saved_at == widget.saved_at
    assert (orders.called, orders.written) == ([], [])


async def test_a_shared_widget_is_listed_for_its_viewers_and_pinned_for_none() -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    widget = await saved(ana, **WHOLE)
    await send(server, ana, "put", f"widgets/{widget.pk}/pin/")

    assert (await _move(server, ana, widget, "shared")).status_code == 200

    assert (await _rows(server, bob))[str(widget.pk)]["pinned"] is False
    assert await _rows(server, bob, "?pinned=1") == {}
    assert await WidgetPin.objects.acount() == 1


async def test_the_scope_a_widget_already_has_is_answered_as_a_move_is() -> None:
    ana, server = await person("ana"), serve()
    frozen = await saved(ana)

    kept = await _move(server, ana, frozen, "personal")

    assert (kept.status_code, read(kept, "saved")["scope"]) == (200, "personal")


async def test_a_shared_snapshot_names_its_saver_in_the_answer() -> None:
    desk, server = await person("desk", first_name="Ana", last_name="press"), serve()
    still = await saved(desk, **SNAPSHOT)

    body = read(await _move(server, desk, still, "shared"), "saved")

    assert (body["scope"], body["savedBy"]) == ("shared", "Ana press")
    assert body["paths"] == [{"path": "", "binding": "frozen"}]


async def test_a_widget_with_a_frozen_path_is_not_shared() -> None:
    ana, server = await person("ana"), serve()
    frozen = await saved(ana)

    refused = await _move(server, ana, frozen, "shared")

    assert refused.status_code == 400
    assert read(refused, "error") == {
        "error": 'A shared live widget cannot freeze "/title".',
        "field": "scope",
        "reason": "frozen_path",
    }
    assert await _scope(frozen) == "personal"


@pytest.mark.parametrize(
    ("binding", "why"),
    [
        (FIXES_ORDER, "fixes ['order'] to a value"),
        (replace(PAYS, tool="gone"), "cannot be reached with your tools"),
    ],
)
async def test_a_button_that_would_stop_working_keeps_the_widget_personal(
    binding: ActionBinding, why: str
) -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE, actions=acts(mark_paid=binding))

    refused = await _move(server, ana, widget, "shared")

    body = read(refused, "error")
    assert (refused.status_code, body["field"]) == (400, "scope")
    assert body["reason"] == "unavailable_button"
    assert 'The button "mark_paid" would stop working once shared' in body["error"]
    assert why in body["error"]
    assert await _scope(widget) == "personal"


async def test_a_host_refuses_to_take_back_what_nobody_would_see(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, server, asked = await person("ana"), serve(), []

    def keeps_viewer(policy: Any, request: Any, widget: Any) -> bool:
        asked.append((request.user, widget.scope))
        return False

    monkeypatch.setattr(OwnerWidgetPolicy, "keeps_viewer", keeps_viewer)
    widget = await saved(ana, **WHOLE, scope="shared")

    refused = await _move(server, ana, widget, "personal")

    body = read(refused, "error")
    assert (refused.status_code, body["field"]) == (400, "scope")
    assert body["reason"] == "no_viewer"
    assert "delete it instead" in body["error"]
    assert (asked, await _scope(widget)) == ([(ana, "personal")], "shared")


@pytest.mark.parametrize(("held", "asked"), [("personal", "shared"), ("shared", "personal")])
async def test_a_recipe_this_release_cannot_read_is_a_refusal_of_the_scope(
    held: str, asked: str
) -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE, scope=held)
    await Widget.objects.filter(pk=widget.pk).aupdate(recipe=BOUND | {"version": 99})

    refused = await _move(server, ana, widget, asked)

    body = read(refused, "error")
    assert (refused.status_code, body["field"]) == (400, "scope")
    assert "reason" not in body


@pytest.mark.parametrize("scope", ["team", "", None, ["shared"], {"to": "shared"}])
async def test_a_scope_that_is_none_is_named(scope: Any) -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE)

    refused = await _move(server, ana, widget, scope)

    assert (refused.status_code, read(refused, "error")["field"]) == (400, "scope")


async def test_a_move_reads_its_scope_and_nothing_else_the_body_holds() -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE)

    empty = await _move(server, ana, widget, None, data="{}")
    typed = await _move(server, ana, widget, "shared", content_type="text/plain")
    more = {"scope": "shared", "title": "Mine", "actions": acts(archive=PAYS)}
    moved = await _move(server, ana, widget, None, data=json.dumps(more))

    assert (empty.status_code, read(empty, "error")["field"]) == (400, "scope")
    assert (typed.status_code, moved.status_code) == (415, 200)
    stored = await Widget.objects.aget()
    assert (stored.scope, stored.title, stored.actions) == ("shared", "Orders", {})


async def test_only_who_may_write_a_widget_moves_it() -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    widget = await saved(ana, **WHOLE, scope="shared")

    refused = await _move(server, bob, widget, "personal")

    assert refused.status_code == 403
    read(refused, "error")
    assert await _scope(widget) == "shared"


async def test_a_snapshot_is_shared_only_where_the_policy_allows_it() -> None:
    ana, server = await person("ana"), serve()
    still = await saved(ana, **SNAPSHOT)

    refused = await _move(server, ana, still, "shared")

    assert refused.status_code == 403
    read(refused, "error")
    assert await _scope(still) == "personal"


async def test_a_widget_deleted_while_it_is_moved_is_a_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE)
    await Widget.objects.all().adelete()
    monkeypatch.setattr(OwnerWidgetPolicy, "visible", lambda policy, request: [widget])

    gone = await _move(server, ana, widget, "shared")

    assert (gone.status_code, read(gone, "error")) == (404, {"error": "not found"})


async def test_sharing_shows_the_saved_values_to_nobody_but_the_saver() -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    widget = await saved(ana, **WHOLE)

    async def sees(user: Any) -> Any:
        path = f"widgets/{widget.pk}/"
        return shown(read(await send(server, user, "get", path), "detail"))

    assert (await _move(server, ana, widget, "shared")).status_code == 200

    assert (await sees(ana), await sees(bob)) == ({"total": 1}, {})


async def test_who_shares_anothers_widget_does_not_become_its_saver() -> None:
    ana, eve, bob = await person("ana"), await person("eve"), await person("bob")
    server = serve()
    widget = await saved(ana, **WHOLE, saved_by=eve)

    assert (await _move(server, ana, widget, "shared")).status_code == 200

    for user, sees in ((eve, {"total": 1}), (ana, {}), (bob, {})):
        path = f"widgets/{widget.pk}/"
        assert shown(read(await send(server, user, "get", path), "detail")) == sees


async def test_a_row_names_the_scopes_this_caller_may_move_the_widget_to() -> None:
    ana, desk, server = await person("ana"), await person("desk", last_name="press"), serve()
    whole = await saved(ana, **WHOLE)
    frozen = await saved(ana)
    unreadable = [await saved(ana, **WHOLE, scope=scope) for scope in ("personal", "shared")]
    stale = Widget.objects.filter(pk__in=[widget.pk for widget in unreadable])
    await stale.aupdate(recipe=BOUND | {"version": 99})
    old = await saved(ana)
    await Widget.objects.filter(pk=old.pk).aupdate(scope="shared")
    still = await saved(ana, **SNAPSHOT)
    shared = await saved(ana, **WHOLE, scope="shared")
    pressed = await saved(desk, **SNAPSHOT)

    async def scopes(user: Any) -> dict[int, Any]:
        rows = await _rows(server, user)
        return {int(pk): row["scopes"] for pk, row in rows.items()}

    assert await scopes(ana) == {
        whole.pk: ["shared"],
        frozen.pk: [],
        **{widget.pk: [] for widget in unreadable},
        old.pk: ["personal"],
        still.pk: [],
        shared.pk: ["personal"],
    }
    others = dict.fromkeys((shared.pk, old.pk, unreadable[1].pk), [])
    assert await scopes(desk) == others | {pressed.pk: ["shared"]}


async def test_a_row_offers_no_move_the_policy_refuses_of_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, server = await person("ana"), serve()
    for scope in ("personal", "shared"):
        await saved(ana, **WHOLE, scope=scope)
    only_personal = lambda self, request, widget: widget.scope == "personal"  # noqa: E731
    offered = lambda rows: [row["scopes"] for row in rows.values()]  # noqa: E731

    with monkeypatch.context() as patch:
        patch.setattr(OwnerWidgetPolicy, "can_write", only_personal)
        assert offered(await _rows(server, ana)) == [[], []]
    monkeypatch.setattr(OwnerWidgetPolicy, "keeps_viewer", lambda *_: False)
    assert offered(await _rows(server, ana)) == [[], ["shared"]]


async def test_a_button_is_checked_when_sharing_and_not_for_the_row() -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE, actions=acts(mark_paid=replace(PAYS, tool="gone")))

    assert (await _rows(server, ana))[str(widget.pk)]["scopes"] == ["shared"]
    assert (await _move(server, ana, widget, "shared")).status_code == 400


async def test_a_shared_widgets_bound_button_may_still_answer_unavailable() -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE, scope="shared", actions=acts(mark_paid=FIXES_ORDER))
    path = f"widgets/{widget.pk}/"

    detail = read(await send(server, ana, "get", path), "detail")
    click = {"name": "mark_paid", "context": {"order": 7}}
    clicked = read(await send(server, ana, "post", f"{path}actions/", click), "actioned")

    assert detail["actions"][0] == {"name": "mark_paid", "binding": "bound"}
    assert clicked == {"status": "unavailable"}


async def test_a_mount_without_the_widgets_toolset_neither_refreshes_nor_acts() -> None:
    ana, bob, shop = await person("ana"), await person("bob"), Orders()
    shop.toolset = FunctionToolset([shop.list_orders, shop.set_status], id="shop")
    widget = await saved(ana, **WHOLE, actions=acts(mark_paid=PAYS))
    assert (await _move(serve(), ana, widget, "shared")).status_code == 200
    path, click = f"widgets/{widget.pk}/", {"name": "mark_paid", "context": {"order": 7}}

    refreshed = read(await send(serve(shop), bob, "post", f"{path}refresh/"), "refresh")
    clicked = read(await send(serve(shop), bob, "post", f"{path}actions/", click), "actioned")

    assert refreshed["paths"] == [{"path": "/total", "status": "unavailable"}]
    assert clicked == {"status": "unavailable"}


def _settle(order: int, status: Literal["open", "paid"]) -> dict[str, Any]:
    return {"order": order, "status": status}


async def test_a_button_bound_to_a_capabilitys_tool_can_be_shared() -> None:
    extras: FunctionToolset[Any] = FunctionToolset(id="extras")
    extras.add_function(_settle, name="settle")
    ana = await person("ana")
    server = serve(capabilities=[Capability[Any](toolsets=[extras])])
    binding = ActionBinding(
        tool="settle", toolset="extras", fixed={"status": "paid"}, context={"order": "/order"}
    )
    widget = await saved(ana, **WHOLE, actions=acts(mark_paid=binding))

    shared = await _move(server, ana, widget, "shared")

    assert shared.status_code == 200, shared.content
    assert await _scope(widget) == "shared"


class _WritesToDefault:
    """A router that writes to ``default``, noting the instance it was asked about."""

    def __init__(self) -> None:
        self.hints: list[Any] = []

    def db_for_write(self, model: Any, **hints: Any) -> str:
        self.hints.append(hints.get("instance"))
        return "default"


async def test_sharing_locks_the_row_on_the_write_alias_when_it_was_read_elsewhere(
    settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    router = _WritesToDefault()
    settings.DATABASE_ROUTERS = [router]
    ana, aliases = await person("ana"), []
    real_find = WidgetsView._find

    def found_on_the_replica(self: Any, request: Any, widget_id: str) -> Any:
        widget = real_find(self, request, widget_id)
        widget._state.db = "replica"
        return widget

    async def change_widget_scope(
        policy: Any, request: Any, widget: Any, *args: Any, **kw: Any
    ) -> Any:
        aliases.append(widget._state.db)
        return await Widget.objects.aget(pk=widget.pk)

    monkeypatch.setattr(WidgetsView, "_find", found_on_the_replica)
    monkeypatch.setattr(widgets_view, "change_widget_scope", change_widget_scope)
    widget = await saved(ana, **WHOLE)
    router.hints.clear()

    assert (await _move(serve(), ana, widget, "shared")).status_code == 200

    assert aliases == ["default"]
    assert widget.pk in [getattr(hint, "pk", None) for hint in router.hints]
