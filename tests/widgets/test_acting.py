from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import Any

import pytest
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django_spec_agents.widgets.actions.bind_actions import bind_actions
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding

from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.widgetapp.models import Widget
from tests.widgetapp.people import (
    PAYS,
    TOTAL,
    WITH_BUTTONS,
    Compiler,
    Orders,
    acts,
    asking,
    button,
    chat,
    chatting,
    person,
    read,
    reads,
    recipe,
    saved,
    send,
    serve,
)

pytestmark = pytest.mark.django_db(transaction=True)
DRAWS_BUTTONS = chatting(("list_orders", {}, "call-1"), ("render_a2ui", WITH_BUTTONS, "draw-1"))
PROPOSED = {
    "action": "mark_paid",
    "tool": "set_status",
    "fixed": [{"argument": "status", "value": "paid"}],
    "context": [{"argument": "order", "key": "order"}],
}
MOUNT = {"action_tools": ["set_status"]}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def _click(name: Any = "mark_paid", **changed: Any) -> dict[str, Any]:
    return {
        "name": name,
        "surfaceId": "orders",
        "sourceComponentId": "pay",
        "timestamp": "2026-12-14T09:00:00Z",
        "context": {"order": 7},
    } | changed


async def _act(server: Any, user: Any, widget: Any, body: Any = None) -> Any:
    path = f"widgets/{widget.pk}/actions/"
    return await send(server, user, "post", path, _click() if body is None else body)


async def _acted(server: Any, user: Any, widget: Any, body: Any = None) -> Any:
    return read(await _act(server, user, widget, body), "actioned")


async def _agreed(server: Any, user: Any, widget: Any) -> Any:
    """The answer to a click the viewer was asked about and agreed to."""
    asked = await _acted(server, user, widget)
    return await _acted(server, user, widget, _click(consent=asked["consent"]["token"]))


async def _save(server: Any, user: Any, **changed: Any) -> Any:
    return await send(server, user, "post", "widgets/", asking(**changed))


async def test_an_action_asks_before_its_tool_runs_and_runs_it_once_agreed() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders), await saved(ana, actions=acts(mark_paid=PAYS))

    asked = await _acted(server, ana, widget)

    assert (asked["status"], orders.written) == ("consent", [])
    token = asked["consent"].pop("token")
    assert asked["consent"] == {
        "tool": "set_status",
        "arguments": {"order": 7, "status": "paid"},
    }
    assert await _acted(server, ana, widget, _click(consent=token)) == {"status": "ok"}
    assert orders.written == [("ana", 7, "paid")]


async def test_a_token_is_good_for_no_other_call_and_no_other_viewer() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    server = serve(orders)
    widget = await saved(
        ana, {"total": 1}, scope="shared", recipe=bound, actions=acts(mark_paid=PAYS)
    )
    token = (await _acted(server, ana, widget))["consent"]["token"]

    other_order = await _acted(server, ana, widget, _click(context={"order": 8}, consent=token))
    other_viewer = await _acted(server, bob, widget, _click(consent=token))

    assert (other_order["status"], other_viewer["status"]) == ("consent", "consent")
    assert orders.written == []
    assert await _agreed(server, bob, widget) == {"status": "ok"}
    assert orders.written == [("bob", 7, "paid")]


async def test_the_card_asks_the_mounts_own_question() -> None:
    ana = await person("ana")
    config = build_ag_ui_config(a2ui_enabled=True, approval_prompts={"set_status": "Pay it?"})
    server = serve(config=config)
    widget = await saved(ana, actions=acts(mark_paid=PAYS))

    assert (await _acted(server, ana, widget))["consent"]["prompt"] == "Pay it?"


async def test_an_action_bound_to_nothing_is_unavailable() -> None:
    ana, orders = await person("ana"), Orders()
    server = serve(orders)
    widget = await saved(ana, actions=acts(mark_paid=replace(PAYS, tool="gone")))
    unreadable = widget.actions | {"old": {}}
    await Widget.objects.filter(pk=widget.pk).aupdate(actions=unreadable)

    for name in ("archive", "mark_paid", "old", ""):
        assert await _acted(server, ana, widget, _click(name)) == {"status": "unavailable"}
    assert orders.written == []


@pytest.mark.parametrize(
    ("error", "status"), [(PermissionDenied("no"), "refused"), (RuntimeError("down"), "failed")]
)
async def test_a_tool_that_refuses_or_breaks_says_only_that(error: Exception, status: str) -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders), await saved(ana, actions=acts(mark_paid=PAYS))
    orders.fails = error

    assert await _agreed(server, ana, widget) == {"status": status}


async def test_a_click_that_lacks_what_the_binding_reads_is_failed() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders), await saved(ana, actions=acts(mark_paid=PAYS))

    assert await _acted(server, ana, widget, _click(context={}, order=7)) == {"status": "failed"}


async def test_a_binding_the_client_sends_is_ignored() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders), await saved(ana, actions=acts(mark_paid=PAYS))
    sent = {
        "tool": "sync_orders",
        "toolset": "orders",
        "arguments": {"order": 1, "status": "open"},
        "fixed": {"status": "open"},
        "actions": acts(archive=PAYS),
    }

    card = (await _acted(server, ana, widget, _click(**sent)))["consent"]
    unbound = await _acted(server, ana, widget, _click("archive", **sent))

    assert (card["tool"], card["arguments"]) == ("set_status", {"order": 7, "status": "paid"})
    assert unbound == {"status": "unavailable"}


async def test_a_binding_sent_with_a_save_is_ignored() -> None:
    ana = await person("ana")
    server = serve(model=DRAWS_BUTTONS, compiler=Compiler({"/total": TOTAL}).model)
    await chat(server, ana)

    response = await _save(server, ana, actions=acts(mark_paid=PAYS))

    assert response.status_code == 201
    assert (await Widget.objects.aget()).actions == {}


async def test_acting_on_a_snapshot_is_a_409() -> None:
    ana = await person("ana")
    widget = await saved(ana, mode="snapshot", recipe=None)

    response = await _act(serve(), ana, widget)

    assert (response.status_code, read(response, "error").keys()) == (409, {"error"})


async def test_a_widget_the_viewer_cannot_see_takes_no_action() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    widget = await saved(ana, actions=acts(mark_paid=PAYS))

    assert (await _act(serve(orders), bob, widget)).status_code == 404


@pytest.mark.parametrize(
    ("changed", "field"),
    [
        ({"name": None}, "name"),
        ({"name": ["mark_paid"]}, "name"),
        ({"context": None}, "context"),
        ({"context": [7]}, "context"),
        ({"consent": True}, "consent"),
    ],
)
async def test_a_field_an_action_does_not_take_is_named(changed: Any, field: str) -> None:
    ana = await person("ana")
    widget = await saved(ana, actions=acts(mark_paid=PAYS))

    response = await _act(serve(), ana, widget, _click(**changed))

    assert (response.status_code, read(response, "error")["field"]) == (400, field)


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400"])
async def test_a_number_no_answer_could_repeat_is_a_400(number: str) -> None:
    ana = await person("ana")
    widget = await saved(ana, actions=acts(mark_paid=PAYS))
    body = '{"name": "mark_paid", "context": {"order": %s}}'
    path, typed = f"widgets/{widget.pk}/actions/", {"content_type": "application/json"}

    refused = await send(serve(), ana, "post", path, data=body % number, **typed)
    taken = await send(serve(), ana, "post", path, data=body % "1.5", **typed)

    assert (refused.status_code, taken.status_code) == (400, 200)


async def test_one_refresh_passes_the_floor_after_an_action_that_ended_ok() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    server = serve(orders)
    widget = await saved(
        ana, {"total": 1}, scope="shared", recipe=bound, actions=acts(mark_paid=PAYS)
    )

    async def refreshed(user: Any) -> int:
        path = f"widgets/{widget.pk}/refresh/"
        return (await send(server, user, "post", path)).status_code

    assert [await refreshed(ana), await refreshed(bob), await refreshed(ana)] == [200, 200, 429]
    assert (await _acted(server, ana, widget))["status"] == "consent"
    assert await refreshed(ana) == 429
    assert await _agreed(server, ana, widget) == {"status": "ok"}
    assert [await refreshed(ana), await refreshed(ana), await refreshed(bob)] == [200, 429, 429]
    orders.fails = RuntimeError("down")
    assert await _agreed(server, ana, widget) == {"status": "failed"}
    assert await refreshed(ana) == 429


async def test_a_live_save_binds_the_buttons_the_mount_lets_a_model_bind() -> None:
    ana, orders = await person("ana"), Orders()
    compiler = Compiler({"/total": TOTAL}, binds=[PROPOSED])
    server = serve(orders, model=DRAWS_BUTTONS, compiler=compiler.model, mount=MOUNT)
    await chat(server, ana)

    response = await _save(server, ana)

    buttons = [
        {"name": "mark_paid", "binding": "bound"},
        {"name": "archive", "binding": "unbound"},
    ]
    widget = await Widget.objects.aget()
    fetched = await send(server, ana, "get", f"widgets/{widget.pk}/")
    assert read(response, "saved")["actions"] == buttons
    assert read(fetched, "detail")["actions"] == buttons
    assert widget.actions == acts(mark_paid=PAYS)
    assert b"set_status" not in response.content + fetched.content
    assert await _agreed(server, ana, widget) == {"status": "ok"}
    assert orders.written == [("ana", 7, "paid")]


async def test_no_model_is_asked_about_buttons_unless_the_mount_names_tools() -> None:
    ana = await person("ana")
    compiler = Compiler({"/total": TOTAL}, binds=[PROPOSED])
    server = serve(model=DRAWS_BUTTONS, compiler=compiler.model)
    await chat(server, ana)

    actions = read(await _save(server, ana), "saved")["actions"]

    assert {action["binding"] for action in actions} == {"unbound"}
    assert (compiler.asked, compiler.asked_to_bind) == (1, 0)


async def test_a_tool_the_host_says_only_reads_is_offered_to_no_button() -> None:
    ana = await person("ana")
    compiler = Compiler({"/total": TOTAL}, binds=[PROPOSED])
    mount = MOUNT | {"read_only_tools": ["set_status"]}
    server = serve(model=DRAWS_BUTTONS, compiler=compiler.model, mount=mount)
    await chat(server, ana)

    assert (await _save(server, ana)).status_code == 201

    assert ((await Widget.objects.aget()).actions, compiler.asked_to_bind) == ({}, 0)


async def test_a_shared_save_keeps_no_proposal_that_fixes_a_value_of_the_savers() -> None:
    ana = await person("ana")
    own = {
        "action": "archive",
        "tool": "set_status",
        "fixed": [{"argument": "status", "value": "paid"}, {"argument": "order", "value": 7}],
        "context": [],
    }
    drawn = WITH_BUTTONS | {"data": {"total": 30}}
    server = serve(
        model=chatting(("list_orders", {}, "call-1"), ("render_a2ui", drawn, "draw-1")),
        compiler=Compiler({"/total": TOTAL}, {"/total": TOTAL}, binds=[PROPOSED, own]).model,
        mount=MOUNT,
    )
    await chat(server, ana)

    shared = read(await _save(server, ana, scope="shared"), "saved")["actions"]
    personal = read(await _save(server, ana), "saved")["actions"]

    assert [action["binding"] for action in shared] == ["bound", "unbound"]
    assert [action["binding"] for action in personal] == ["bound", "bound"]


async def test_a_snapshot_binds_no_button() -> None:
    ana, compiler = await person("ana"), Compiler(binds=[PROPOSED])
    mount = MOUNT | {"actions": {"mark_paid": PAYS}}
    server = serve(model=DRAWS_BUTTONS, compiler=compiler.model, mount=mount)
    await chat(server, ana)

    body = read(await _save(server, ana, mode="snapshot"), "saved")

    assert {action["binding"] for action in body["actions"]} == {"unbound"}
    assert ((await Widget.objects.aget()).actions, compiler.asked_to_bind) == ({}, 0)


async def test_the_hosts_own_binding_wins_over_a_proposal() -> None:
    ana = await person("ana")
    compiler = Compiler({"/total": TOTAL}, binds=[PROPOSED, PROPOSED | {"action": "archive"}])
    reopens = replace(PAYS, fixed={"status": "open"})
    mount = MOUNT | {"actions": {"mark_paid": reopens, "not_drawn": PAYS}}
    server = serve(model=DRAWS_BUTTONS, compiler=compiler.model, mount=mount)
    await chat(server, ana)

    assert (await _save(server, ana)).status_code == 201

    assert (await Widget.objects.aget()).actions == acts(mark_paid=reopens, archive=PAYS)
    assert compiler.asked_to_bind == 1


async def test_no_model_is_asked_about_buttons_the_host_binds_itself() -> None:
    ana = await person("ana")
    compiler = Compiler({"/total": TOTAL}, binds=[PROPOSED])
    mount = MOUNT | {"actions": {"mark_paid": PAYS, "archive": PAYS}}
    server = serve(model=DRAWS_BUTTONS, compiler=compiler.model, mount=mount)
    await chat(server, ana)

    assert (await _save(server, ana)).status_code == 201

    assert (await Widget.objects.aget()).actions == acts(mark_paid=PAYS, archive=PAYS)
    assert compiler.asked_to_bind == 0


async def test_a_hosts_binding_is_left_out_where_one_button_sends_less_than_it_reads(
    caplog: Any,
) -> None:
    ana = await person("ana")
    components = [*WITH_BUTTONS["components"], button("pay-2", "mark_paid", {"other": 1})]
    drawn = WITH_BUTTONS | {"components": components}
    server = serve(
        model=chatting(("list_orders", {}, "call-1"), ("render_a2ui", drawn, "draw-1")),
        compiler=Compiler({"/total": TOTAL}).model,
        mount={"actions": {"mark_paid": PAYS, "archive": PAYS}},
    )
    await chat(server, ana)

    assert (await _save(server, ana)).status_code == 201

    assert (await Widget.objects.aget()).actions == acts(archive=PAYS)
    assert "'mark_paid'" in caplog.text


async def test_a_widget_whose_buttons_alone_are_bound_is_saved_live() -> None:
    ana, orders = await person("ana"), Orders()
    mount = {"actions": {"mark_paid": PAYS}}
    server = serve(orders, model=DRAWS_BUTTONS, compiler=_freezes().model, mount=mount)
    await chat(server, ana)

    body = read(await _save(server, ana), "saved")

    assert (body["mode"], {path["binding"] for path in body["paths"]}) == ("live", {"frozen"})
    widget = await Widget.objects.aget()
    refreshed = await send(server, ana, "post", f"widgets/{widget.pk}/refresh/")
    assert read(refreshed, "refresh") == {"paths": [], "version": 1}
    assert await _agreed(server, ana, widget) == {"status": "ok"}


async def test_a_compile_that_failed_is_a_503_even_where_a_button_is_bound() -> None:
    ana = await person("ana")
    down = Compiler(RuntimeError("down"))
    mount = {"actions": {"mark_paid": PAYS}}
    server = serve(model=DRAWS_BUTTONS, compiler=down.model, mount=mount)
    await chat(server, ana)

    assert (await _save(server, ana)).status_code == 503
    assert not await Widget.objects.aexists()


@pytest.mark.parametrize(
    ("binds", "host", "status"),
    [
        (RuntimeError("down"), {}, 503),
        ([], {}, 400),
        (RuntimeError("down"), {"archive": PAYS}, 201),
    ],
)
async def test_a_failed_binding_is_worth_another_try_only_where_nothing_else_is_bound(
    binds: Any, host: dict[str, ActionBinding], status: int
) -> None:
    ana = await person("ana")
    compiler = _freezes(binds=binds)
    server = serve(model=DRAWS_BUTTONS, compiler=compiler.model, mount=MOUNT | {"actions": host})
    await chat(server, ana)

    response = await _save(server, ana)

    assert (response.status_code, compiler.asked_to_bind) == (status, 1)


async def test_a_binding_that_ran_out_of_time_is_worth_another_try(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    at_once = partial(bind_actions, timeout=0)
    monkeypatch.setattr("django_ag_ui.widgets.widget_saver.bind_actions", at_once)
    server = serve(model=DRAWS_BUTTONS, compiler=_freezes(binds=[PROPOSED]).model, mount=MOUNT)
    await chat(server, ana)

    assert (await _save(server, ana)).status_code == 503


async def test_a_failed_binding_leaves_a_widget_that_refreshes_with_dead_buttons() -> None:
    ana = await person("ana")
    compiler = Compiler({"/total": TOTAL}, binds=RuntimeError("down"))
    server = serve(model=DRAWS_BUTTONS, compiler=compiler.model, mount=MOUNT)
    await chat(server, ana)

    body = read(await _save(server, ana), "saved")

    assert {action["binding"] for action in body["actions"]} == {"unbound"}


def _freezes(**options: Any) -> Compiler:
    """A compiler that works and finds nothing it can bind."""
    return Compiler({}, {}, {}, **options)
