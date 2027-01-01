from __future__ import annotations

import asyncio
import datetime
import logging
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.cache import cache
from django.core.cache.backends.base import BaseCache
from django.core.exceptions import PermissionDenied
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope

from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.widgets import widget_refresher
from django_ag_ui.widgets.widget_refresher import WidgetRefresher
from tests.widgetapp.models import Widget
from tests.widgetapp.people import (
    DATA,
    READ,
    TOTAL,
    Orders,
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
# Searched for in whole responses, so it must not turn up by chance: no timestamp is signed,
# and a UUID has no dash followed by 15 digits, nor any dash where it is written without them.
SECRET = -987654321012345
CLIENT = recipe(
    reads("c1"),
    reads("c2", "read_page", "client"),
    paths={
        "/total": (["c1"], TOTAL),
        "/page": (["c2"], "calls.c2.title"),
        "/both": (["c1", "c2"], "$sum([calls.c1.rows.total]) + calls.c2.count"),
    },
)
PAGE = {"total": 30, "page": "Saver's page", "both": 31}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


async def _refresh(server: Any, user: Any, widget: Any, body: Any = None) -> Any:
    return await send(server, user, "post", f"widgets/{widget.pk}/refresh/", body)


async def _fetch(server: Any, user: Any, widget: Any) -> Any:
    return read(await send(server, user, "get", f"widgets/{widget.pk}/"), "detail")


async def test_a_refresh_reads_each_bound_path_as_the_viewer() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders), await saved(ana)
    orders.rows["ana"] = [1, 2]

    response = await _refresh(server, ana, widget)

    assert response.status_code == 200
    total = {"path": "/total", "status": "ok", "value": 3}
    assert read(response, "refresh") == {"paths": [total], "version": 1}
    assert shown(await _fetch(server, ana, widget)) == {"title": "This month", "total": 3}


async def test_another_viewer_never_sees_the_savers_values_or_the_recipe() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    server = serve(orders)
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    widget = await saved(ana, {"total": SECRET}, scope="shared", recipe=bound)
    orders.rows["bob"] = [5]

    listed = await send(server, bob, "get", "widgets/")
    before = await send(server, bob, "get", f"widgets/{widget.pk}/")
    refreshed = await _refresh(server, bob, widget)
    after = await _fetch(server, bob, widget)

    assert shown(read(before, "detail")) == {}
    assert (read(refreshed)["paths"][0]["value"], shown(after)) == (5, {"total": 5})
    assert shown(await _fetch(server, ana, widget)) == {"total": SECRET}
    for response in (listed, before, refreshed):
        assert str(SECRET).encode() not in response.content
        assert b"list_orders" not in response.content
        assert b"$sum" not in response.content


@pytest.mark.parametrize(
    ("error", "status"), [(PermissionDenied("no"), "refused"), (RuntimeError("down"), "failed")]
)
async def test_a_failed_refresh_never_falls_back_to_the_savers_values(
    error: Exception, status: str
) -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    server = serve(orders)
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    widget = await saved(ana, {"total": SECRET}, scope="shared", recipe=bound)
    orders.fails = error

    body = read(await _refresh(server, bob, widget), "refresh")

    assert body == {"paths": [{"path": "/total", "status": status}], "version": 1}
    assert shown(await _fetch(server, bob, widget)) == {}


async def test_the_saver_sees_an_emptied_path_after_their_own_failed_refresh() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders), await saved(ana)
    orders.fails = RuntimeError("down")

    await _refresh(server, ana, widget)

    assert shown(await _fetch(server, ana, widget)) == {"title": "This month"}


async def test_each_viewer_has_one_refresh_an_interval() -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    server = serve(orders)
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    widget = await saved(ana, {"total": 1}, scope="shared", recipe=bound)

    answers = [await _refresh(server, user, widget) for user in (ana, ana, bob)]

    assert [answer.status_code for answer in answers] == [200, 429, 200]
    read(answers[1], "error")
    assert 85 <= int(answers[1]["Retry-After"]) <= 91
    assert orders.called == ["ana", "bob"]
    assert (await _fetch(server, ana, widget))["minRefreshSeconds"] == 91


async def test_the_browsers_calls_are_asked_for_and_their_results_finish_the_refresh() -> None:
    ana, orders = await person("ana"), Orders()
    server = serve(orders, mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, recipe=CLIENT)

    first = read(await _refresh(server, ana, widget), "refresh")
    results = {"c2": {"title": "Mine", "count": 4}, "c1": {"rows": [{"total": 9}]}, "zz": 1}
    second = await _refresh(server, ana, widget, {"clientResults": results})
    again = await _refresh(server, ana, widget, {"clientResults": results})

    assert first == {
        "paths": [
            {"path": "/both", "status": "client"},
            {"path": "/page", "status": "client"},
            {"path": "/total", "status": "ok", "value": 30},
        ],
        "clientCalls": [{"id": "c2", "tool": "read_page", "args": {}}],
        "version": 1,
    }
    assert (second.status_code, read(second, "refresh")) == (
        200,
        {
            "paths": [
                {"path": "/both", "status": "ok", "value": 34},
                {"path": "/page", "status": "ok", "value": "Mine"},
                {"path": "/total", "status": "ok", "value": 30},
            ],
            "version": 1,
        },
    )
    assert again.status_code == 409
    assert orders.called == ["ana"]
    assert shown(await _fetch(server, ana, widget)) == {"total": 30, "page": "Mine", "both": 34}


async def test_a_missing_browser_result_fails_its_paths_alone() -> None:
    ana = await person("ana")
    server = serve(mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, recipe=CLIENT)
    await _refresh(server, ana, widget)

    body = read(await _refresh(server, ana, widget, {"clientResults": {}}), "refresh")

    assert [path["status"] for path in body["paths"]] == ["failed", "failed", "ok"]


async def test_a_path_the_browser_cannot_finish_is_not_left_waiting_for_it() -> None:
    ana, orders = await person("ana"), Orders()
    server = serve(orders, mount={"client_tools": ["read_page"]})
    both = recipe(
        reads("c1"),
        reads("c2", "read_page", "client"),
        paths={"/both": (["c1", "c2"], "calls.c1.rows[0].total + calls.c2.count")},
    )
    widget = await saved(ana, {"both": 1}, recipe=both)
    orders.fails = RuntimeError("down")

    body = read(await _refresh(server, ana, widget), "refresh")

    assert body == {"paths": [{"path": "/both", "status": "failed"}], "version": 1}


async def test_a_browser_tool_the_host_no_longer_names_is_refused() -> None:
    ana = await person("ana")
    widget = await saved(ana, PAGE, recipe=CLIENT)

    body = read(await _refresh(serve(), ana, widget), "refresh")

    assert [path["status"] for path in body["paths"]] == ["refused", "refused", "ok"]
    assert "clientCalls" not in body


async def test_a_second_leg_needs_a_first_one_of_the_same_version_and_viewer() -> None:
    ana, bob = await person("ana"), await person("bob")
    server = serve(mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, scope="shared", recipe=CLIENT)
    results = {"clientResults": {"c2": {"title": "Mine", "count": 4}}}

    early = await _refresh(server, ana, widget, results)
    await _refresh(server, ana, widget)
    other = await _refresh(server, bob, widget, results)
    widget.version = 2
    await widget.asave(update_fields=["version"])
    stale = await _refresh(server, ana, widget, results)

    assert [answer.status_code for answer in (early, other, stale)] == [409, 409, 409]


async def test_a_second_leg_computes_at_the_time_of_the_first(monkeypatch: Any) -> None:
    ana = await person("ana")
    server = serve(mount={"client_tools": ["read_page"]})
    dated = recipe(
        reads("c2", "read_page", "client"),
        paths={"/at": (["c2"], "calls.c2.title & $params.now")},
    ) | {"parameters": {"now": {"kind": "now"}}}
    widget = await saved(ana, {"at": "x"}, recipe=dated)

    first = datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.UTC)
    clock = SimpleNamespace(datetime=SimpleNamespace(now=lambda tz: first), UTC=datetime.UTC)
    monkeypatch.setattr(widget_refresher, "datetime", clock)
    await _refresh(server, ana, widget)
    monkeypatch.undo()
    body = read(await _refresh(server, ana, widget, {"clientResults": {"c2": {"title": "T"}}}))

    assert body["paths"][0]["value"].startswith("T2026-01-02T03:04:05")


async def test_a_snapshot_is_never_refreshed() -> None:
    ana, orders = await person("ana"), Orders()
    widget = await saved(ana, mode="snapshot", recipe=None)

    answers = [await _refresh(serve(orders), ana, widget, body) for body in ({}, {}, None)]

    assert [answer.status_code for answer in answers] == [409, 409, 409]
    assert (read(answers[0], "error").keys(), orders.called) == ({"error"}, [])


async def test_a_recipe_this_release_cannot_read_empties_the_widget_for_others(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ana, bob = await person("ana"), await person("bob")
    server = serve()
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    widget = await saved(ana, {"total": SECRET}, scope="shared", recipe=bound)
    widget.recipe = bound | {"version": 99}
    await type(widget).objects.filter(pk=widget.pk).aupdate(recipe=widget.recipe)

    detail = await _fetch(server, bob, widget)
    with caplog.at_level(logging.WARNING, "django_ag_ui.widgets"):
        body = read(await _refresh(server, bob, widget), "refresh")
    second = await _refresh(server, bob, widget, {"clientResults": {}})

    assert (shown(detail), detail["paths"]) == ({}, [{"path": "", "binding": "bound"}])
    assert body == {"paths": [{"path": "", "status": "unavailable"}], "version": 1}
    assert "save it again" in caplog.text
    assert second.status_code == 409


async def test_a_path_that_gives_no_value_is_logged_by_its_code_alone(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ana = await person("ana")
    broken = recipe(reads("c1"), paths={"/secret key": (["c1"], "$number(calls.c1.rows)")})
    widget = await saved(ana, {"secret key": 1}, recipe=broken)

    with caplog.at_level(logging.WARNING, "django_ag_ui.widgets"):
        body = read(await _refresh(serve(), ana, widget), "refresh")

    assert body["paths"] == [{"path": "/secret key", "status": "failed"}]
    (record,) = [r for r in caplog.records if r.name == "django_ag_ui.widgets"]
    assert f"widget {widget.pk}" in record.getMessage()
    assert "secret key" not in record.getMessage()


@pytest.mark.parametrize(
    ("extra", "status"),
    [
        ({"data": "{}", "content_type": "text/plain"}, 415),
        ({"data": "{", "content_type": "application/json"}, 400),
        ({"data": "[" * 100_000, "content_type": "application/json"}, 400),
        ({"data": "[]", "content_type": "application/json"}, 400),
        ({"data": '{"clientResults": []}', "content_type": "application/json"}, 400),
    ],
)
async def test_a_body_the_route_does_not_take(extra: Any, status: int) -> None:
    ana = await person("ana")
    widget = await saved(ana)

    response = await send(serve(), ana, "post", f"widgets/{widget.pk}/refresh/", **extra)

    assert response.status_code == status
    read(response, "error")


async def test_the_surfaces_own_data_model_is_emptied_for_another_viewer() -> None:
    ana, bob = await person("ana"), await person("bob")
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    created = {"surfaceId": "s", "catalogId": "cat", "dataModel": {"total": SECRET}}
    operations = [{"version": "1.0", "createSurface": created}]
    widget = await saved(ana, scope="shared", recipe=bound, operations=operations)

    detail = await _fetch(serve(), bob, widget)

    assert detail["operations"][0]["createSurface"]["dataModel"] == {}
    assert DATA["total"] == 30


async def test_a_refresh_never_calls_a_tool_the_mounts_guard_would_ask_about() -> None:
    ana, orders = await person("ana"), Orders()
    guard = ToolGuardConfig(enabled=True, require_approval=frozenset({"list_orders"}))
    config = build_ag_ui_config(a2ui_enabled=True, tool_guard=guard)
    widget = await saved(ana)

    body = read(await _refresh(serve(orders, config=config), ana, widget), "refresh")

    assert body == {"paths": [{"path": "/total", "status": "refused"}], "version": 1}
    assert orders.called == []


async def test_a_refresh_calls_an_unhinted_tool_only_where_the_host_says_it_reads() -> None:
    ana, orders = await person("ana"), Orders()
    synced = recipe(reads("c1", "sync_orders"), paths={"/total": (["c1"], TOTAL)})
    widgets = [await saved(ana, {"total": 1}, recipe=synced) for _ in range(2)]

    silent = read(await _refresh(serve(orders), ana, widgets[0]), "refresh")
    assert orders.called == []
    named = serve(orders, mount={"read_only_tools": ["sync_orders"]})
    body = read(await _refresh(named, ana, widgets[1]), "refresh")

    assert (silent["paths"][0]["status"], body["paths"][0]["status"]) == ("refused", "ok")


async def test_two_mounts_over_one_model_share_no_floor_and_no_shown_value() -> None:
    ana, orders = await person("ana"), Orders()
    one, two = serve(orders, namespace="one"), serve(orders, namespace="two")
    widget = await saved(ana)
    orders.rows["ana"] = [1, 2]

    assert (await _refresh(one, ana, widget)).status_code == 200
    assert shown(await _fetch(two, ana, widget)) == DATA
    assert (await _refresh(two, ana, widget)).status_code == 200


async def test_the_floor_outlives_a_new_version_so_saving_again_buys_no_refresh() -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana)

    first = await _refresh(server, ana, widget)
    await type(widget).objects.filter(pk=widget.pk).aupdate(version=2)
    again = await _refresh(server, ana, widget)

    assert (first.status_code, again.status_code) == (200, 429)


async def test_the_fetch_and_both_legs_name_the_version_they_read_and_no_list_row_does() -> None:
    ana = await person("ana")
    server = serve(mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, recipe=CLIENT, version=7)

    fetched = await _fetch(server, ana, widget)
    first = read(await _refresh(server, ana, widget), "refresh")
    second = await _refresh(server, ana, widget, {"clientResults": {"c2": {"title": "T"}}})
    listed = read(await send(server, ana, "get", "widgets/"), "list")

    assert [body["version"] for body in (fetched, first, read(second, "refresh"))] == [7, 7, 7]
    assert "version" not in listed["widgets"][0]


async def test_the_next_refresh_names_the_version_a_save_made_and_a_share_makes_none() -> None:
    ana, server = await person("ana"), serve()
    bound = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
    widget = await saved(ana, {"total": 1}, recipe=bound)
    draft = WidgetDraft(
        title="Orders",
        scope=WidgetScope.SHARED,
        mode=WidgetMode.LIVE,
        operations=widget.operations,
        recipe=widget.get_recipe(),
    )

    share = {"data": '{"scope": "shared"}', "content_type": "application/json"}
    await send(server, ana, "patch", f"widgets/{widget.pk}/", **share)
    moved = await _fetch(server, ana, widget)
    policy, request = Widget.widget_policy(), SimpleNamespace(user=ana)
    await sync_to_async(save_widget)(policy, request, draft, widget)
    refreshed = read(await _refresh(server, ana, widget), "refresh")

    assert (moved["scope"], moved["version"], refreshed["version"]) == ("shared", 1, 2)


async def test_a_second_leg_is_refused_when_the_recipe_became_unreadable_after_the_first() -> None:
    ana = await person("ana")
    server = serve(mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, recipe=CLIENT)
    first = read(await _refresh(server, ana, widget), "refresh")
    await type(widget).objects.filter(pk=widget.pk).aupdate(recipe=CLIENT | {"version": 99})

    second = await _refresh(server, ana, widget, {"clientResults": {"c2": {"title": "T"}}})

    assert (first["clientCalls"][0]["id"], second.status_code) == ("c2", 409)


async def test_a_path_a_failed_call_stopped_is_not_logged_as_one_that_gave_no_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ana, orders = await person("ana"), Orders()
    widget = await saved(ana)
    orders.fails = RuntimeError("down")

    with caplog.at_level(logging.WARNING, "django_ag_ui.widgets"):
        body = read(await _refresh(serve(orders), ana, widget), "refresh")

    assert body["paths"] == [{"path": "/total", "status": "failed"}]
    assert [r for r in caplog.records if r.name == "django_ag_ui.widgets"] == []


def _crash_once(monkeypatch: Any, meanwhile: Any = None) -> None:
    """The next evaluation, of either leg, awaits ``meanwhile`` and raises; later ones run."""
    evaluate = WidgetRefresher._evaluate

    async def crash(*args: Any) -> Any:
        monkeypatch.setattr(WidgetRefresher, "_evaluate", evaluate)
        if meanwhile is not None:
            await meanwhile()
        raise RuntimeError("crashed")

    monkeypatch.setattr(WidgetRefresher, "_evaluate", crash)


def _cached(kind: str) -> str:
    """The one key of this kind, without the prefix Django puts before it."""
    [key] = [key for key in cache._cache if f":{kind}:" in key]
    return key.split(":", 2)[2]


@pytest.mark.parametrize("step", ["readable_recipe", "replay_tool_call", "_answer"])
async def test_a_refresh_that_crashed_at_any_step_does_not_hold_back_the_next(
    monkeypatch: Any, step: str
) -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana)

    def crash(*args: Any, **options: Any) -> Any:
        raise RuntimeError("crashed")

    with monkeypatch.context() as patched:
        patched.setattr(widget_refresher, step, crash)
        with pytest.raises(RuntimeError, match="crashed"):
            await _refresh(server, ana, widget)
    answers = [await _refresh(server, ana, widget) for _ in range(2)]

    assert [answer.status_code for answer in answers] == [200, 429]


async def test_a_deps_factory_that_raised_once_does_not_hold_back_the_next_refresh() -> None:
    ana, raised = await person("ana"), []

    def deps(request: Any) -> AgentDeps:
        if not raised:
            raised.append(request)
            raise RuntimeError("crashed")
        return AgentDeps(user=request.user)

    server, widget = serve(deps_factory=deps), await saved(ana)

    with pytest.raises(RuntimeError, match="crashed"):
        await _refresh(server, ana, widget)

    assert (await _refresh(server, ana, widget)).status_code == 200


async def test_a_crash_while_finishing_does_not_hold_back_the_next_refresh(
    monkeypatch: Any,
) -> None:
    ana, orders = await person("ana"), Orders()
    server = serve(orders, mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, recipe=CLIENT)
    await _refresh(server, ana, widget)
    _crash_once(monkeypatch)

    with pytest.raises(RuntimeError, match="crashed"):
        await _refresh(server, ana, widget, {"clientResults": {}})
    after = await _refresh(server, ana, widget)

    assert (after.status_code, orders.called) == (200, ["ana", "ana"])


@pytest.mark.parametrize("body", [None, {"clientResults": {}}])
async def test_a_crash_frees_no_wait_another_request_took_meanwhile(
    monkeypatch: Any, body: Any
) -> None:
    """The clock stands still, so the two waits end at the same time and only their ids differ."""
    monkeypatch.setattr(widget_refresher, "time", SimpleNamespace(time=lambda: 1000.0))
    ana, orders = await person("ana"), Orders()
    server = serve(orders, mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, recipe=CLIENT)
    others = []

    async def meanwhile() -> None:
        await cache.adelete(_cached("wait"))
        others.append((await _refresh(server, ana, widget)).status_code)

    if body is not None:
        await _refresh(server, ana, widget)
    _crash_once(monkeypatch, meanwhile)

    with pytest.raises(RuntimeError, match="crashed"):
        await _refresh(server, ana, widget, body)
    after = await _refresh(server, ana, widget)

    assert (others, after.status_code) == ([200], 429)
    assert orders.called == ["ana", "ana"]


async def test_a_tool_that_failed_still_spends_the_refresh() -> None:
    ana, orders = await person("ana"), Orders()
    server, widget = serve(orders), await saved(ana)
    orders.fails = RuntimeError("down")

    answers = [await _refresh(server, ana, widget) for _ in range(2)]

    assert [answer.status_code for answer in answers] == [200, 429]
    assert orders.called == ["ana"]


async def test_a_cancelled_refresh_stays_spent() -> None:
    ana, orders, started = await person("ana"), Orders(), asyncio.Event()

    async def hang() -> None:
        if not started.is_set():
            started.set()
            await asyncio.Event().wait()

    orders.toolset.add_function(hang, name="hang", metadata=READ)
    server = serve(orders)
    bound = recipe(reads("c1", "hang"), paths={"/total": (["c1"], "calls.c1")})
    widget = await saved(ana, {"total": 1}, recipe=bound)

    leaving = asyncio.ensure_future(_refresh(server, ana, widget))
    await asyncio.wait_for(started.wait(), 10)
    leaving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leaving

    assert (await _refresh(server, ana, widget)).status_code == 429


async def test_a_crash_is_raised_even_where_the_cache_cannot_give_the_wait_back(
    monkeypatch: Any, caplog: pytest.LogCaptureFixture
) -> None:
    ana, server = await person("ana"), serve()
    widget = await saved(ana)
    _crash_once(monkeypatch)

    async def down(*args: Any, **options: Any) -> Any:
        raise ConnectionError("redis://user:hunter2@cache refused")

    with monkeypatch.context() as patched:
        patched.setattr(BaseCache, "adelete", down)
        with pytest.raises(RuntimeError, match="crashed"):
            await _refresh(server, ana, widget)

    assert f"The wait of widget {widget.pk} could not be given back: ConnectionError" in caplog.text
    assert "hunter2" not in caplog.text


async def test_a_leg_that_began_on_an_older_release_still_finishes_and_names_no_wait(
    monkeypatch: Any,
) -> None:
    ana, server = await person("ana"), serve(mount={"client_tools": ["read_page"]})
    widget = await saved(ana, PAGE, recipe=CLIENT)
    await _refresh(server, ana, widget)
    key = _cached("pending")
    older = {name: kept for name, kept in (await cache.aget(key)).items() if name != "wait"}
    await cache.aset(key, older)

    finished = await _refresh(server, ana, widget, {"clientResults": {"c2": {"title": "Mine"}}})
    await cache.aset(key, older)
    _crash_once(monkeypatch)
    with pytest.raises(RuntimeError, match="crashed"):
        await _refresh(server, ana, widget, {"clientResults": {}})

    assert finished.status_code == 200
    assert (await _refresh(server, ana, widget)).status_code == 429


async def test_the_wait_of_an_older_release_is_neither_read_nor_replaced() -> None:
    """It is a number under ``floor``, and a worker of that release subtracts from what it reads."""
    ana, server = await person("ana"), serve()
    widget = await saved(ana)
    await _refresh(server, ana, widget)
    older = _cached("wait").replace(":wait:", ":floor:")
    cache.clear()
    await cache.aset(older, 1000.0)

    answers = [await _refresh(server, ana, widget) for _ in range(2)]

    assert [answer.status_code for answer in answers] == [200, 429]
    assert await cache.aget(older) == 1000.0
