from __future__ import annotations

import json
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.cache import cache
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.widgets.compiler.compile_recipe import compile_recipe
from django_spec_agents.widgets.recipe import RecipeEvaluator
from pydantic_ai.messages import ModelRequest, ToolReturnPart

from django_ag_ui.agent.a2ui_activity import a2ui_activity
from django_ag_ui.agent.fixed_window_throttle import FixedWindowThrottle
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import A2UI_SCHEMA_CONTEXT_DESCRIPTION
from tests.widgetapp.models import OwnerWidgetPolicy, Widget
from tests.widgetapp.people import (
    DATA,
    SURFACE,
    TOTAL,
    Compiler,
    asking,
    chat,
    chatting,
    person,
    read,
    send,
    serve,
)

pytestmark = pytest.mark.django_db(transaction=True)
_CATALOG = Path(__file__).parent.parent / "fixtures/a2ui_middleware/basic_catalog_1_0.json"
_CATALOG_ID = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


@pytest.fixture(autouse=True)
def _still_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = SimpleNamespace(time=lambda: 1_000_020.0)
    monkeypatch.setattr("django_ag_ui.agent.fixed_window_throttle.time", clock)


async def test_a_live_save_binds_what_the_chats_own_calls_give_again() -> None:
    ana, compiler = await person("ana"), Compiler({"/total": TOTAL})
    server = serve(compiler=compiler.model)
    await chat(server, ana)

    response = await send(server, ana, "post", "widgets/", asking())

    body = read(response, "saved")
    widget = await Widget.objects.aget()
    assert response.status_code == 201
    assert body == {
        "id": str(widget.pk),
        "title": "Orders",
        "scope": "personal",
        "mode": "live",
        "paths": [
            {"path": "/total", "binding": "bound"},
            {"path": "/title", "binding": "frozen"},
        ],
        "actions": [],
    }
    (call,) = widget.recipe["calls"]
    assert (call["tool"], call["toolset"], call["side"]) == ("list_orders", "orders", "server")
    assert widget.recipe["timezone"] == "Europe/Lisbon"
    assert widget.operations[-1]["updateDataModel"]["value"] == DATA
    assert (widget.owner_id, widget.saved_by_id) == (ana.pk, ana.pk)


async def test_a_recipe_or_a_binding_in_the_body_is_ignored() -> None:
    ana, compiler = await person("ana"), Compiler({"/total": TOTAL})
    server = serve(compiler=compiler.model)
    await chat(server, ana)
    sent = asking(recipe={"paths": {"/x": {}}}, paths=[{"path": "/title", "binding": "bound"}])

    body = read(await send(server, ana, "post", "widgets/", sent), "saved")

    assert [path["path"] for path in body["paths"]] == ["/total", "/title"]
    assert list((await Widget.objects.aget()).recipe["paths"]) == ["/total"]


async def test_a_snapshot_asks_no_model_and_keeps_every_path_frozen() -> None:
    ana, compiler = await person("ana", first_name="Ana", last_name="Sousa"), Compiler()
    server = serve(compiler=compiler.model)
    await chat(server, ana)

    response = await send(server, ana, "post", "widgets/", asking(mode="snapshot"))

    body, widget = read(response, "saved"), await Widget.objects.aget()
    assert (response.status_code, compiler.asked) == (201, 0)
    assert body["paths"] == [{"path": "", "binding": "frozen"}]
    assert (body["savedBy"], body["savedAt"]) == ("Ana Sousa", widget.saved_at.isoformat())
    assert (widget.mode, widget.recipe) == ("snapshot", None)


async def test_a_shared_snapshot_is_refused_unless_the_policy_allows_it() -> None:
    ana, desk = await person("ana"), await person("desk", last_name="press")
    server = serve(compiler=Compiler().model)
    await chat(server, ana)
    await chat(server, desk, thread="t2", run="r2")
    sent = asking(mode="snapshot", scope="shared")

    refused = await send(server, ana, "post", "widgets/", sent)
    allowed = await send(server, desk, "post", "widgets/", sent | {"threadId": "t2"})

    assert (refused.status_code, allowed.status_code) == (403, 201)
    read(refused, "error")
    assert read(allowed, "saved")["scope"] == "shared"
    assert await Widget.objects.acount() == 1


async def test_a_policy_that_says_nothing_of_shared_snapshots_refuses_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(OwnerWidgetPolicy, "allows_shared_snapshot")
    desk = await person("desk", last_name="press")
    server = serve(compiler=Compiler().model)
    await chat(server, desk)

    sent = asking(mode="snapshot", scope="shared")
    assert (await send(server, desk, "post", "widgets/", sent)).status_code == 403


async def test_a_caller_the_policy_lets_write_nothing_is_refused() -> None:
    guest = await person("guest", last_name="guests")
    server = serve(compiler=Compiler().model)
    await chat(server, guest)

    response = await send(server, guest, "post", "widgets/", asking(mode="snapshot"))

    assert response.status_code == 403


class _CountingThrottle(FixedWindowThrottle):
    asked = 0

    def consume(self, request: Any) -> int | None:
        self.asked += 1
        return super().consume(request)


async def test_a_live_save_by_a_caller_who_may_not_write_asks_no_model_and_spends_no_place() -> (
    None
):
    guest, compiler = await person("guest", last_name="guests"), Compiler({"/total": TOTAL})
    throttle = _CountingThrottle(max_runs=1, per_seconds=60)
    server = serve(compiler=compiler.model, mount={"throttle": throttle})
    await chat(server, guest)

    response = await send(server, guest, "post", "widgets/", asking())

    assert response.status_code == 403, response.content
    assert (compiler.asked, throttle.asked, await Widget.objects.acount()) == (0, 0, 0)


@pytest.mark.parametrize(
    ("answers", "scope", "status", "said"),
    [
        ([{}, {}, {}], "personal", 400, {"field": "mode"}),
        ([RuntimeError("down")], "personal", 503, {}),
        ([{"/total": TOTAL}], "shared", 400, {"field": "scope", "reason": "frozen_path"}),
        ([{"/total": TOTAL, "/title": "calls"}, RuntimeError("down")], "shared", 503, {}),
    ],
)
async def test_a_live_save_that_cannot_be_live_is_never_kept_as_something_else(
    answers: list[Any], scope: str, status: int, said: dict[str, str]
) -> None:
    ana = await person("ana")
    server = serve(compiler=Compiler(*answers).model)
    await chat(server, ana)

    response = await send(server, ana, "post", "widgets/", asking(scope=scope))

    body = read(response, "error")
    assert (response.status_code, body) == (status, {"error": body["error"]} | said)
    assert not await Widget.objects.aexists()


async def test_a_save_that_ran_out_of_time_or_has_no_evaluator_is_worth_another_try(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    broken = {"evaluator": RecipeEvaluator(interpreter="/no/such/python")}
    server = serve(compiler=Compiler({"/total": TOTAL}).model, mount=broken)
    await chat(server, ana)
    unavailable = await send(server, ana, "post", "widgets/", asking())

    at_once = partial(compile_recipe, timeout=0)
    monkeypatch.setattr("django_ag_ui.widgets.widget_saver.compile_recipe", at_once)
    server = serve(compiler=Compiler({"/total": TOTAL}).model)
    timed_out = await send(server, ana, "post", "widgets/", asking())

    assert (unavailable.status_code, timed_out.status_code) == (503, 503)


async def test_what_was_proven_before_the_model_failed_is_enough_for_a_personal_widget() -> None:
    ana = await person("ana")
    drafts = Compiler({"/total": TOTAL, "/title": "calls"}, RuntimeError("down"))
    server = serve(compiler=drafts.model)
    await chat(server, ana)

    assert (await send(server, ana, "post", "widgets/", asking())).status_code == 201


@pytest.mark.parametrize(
    ("changed", "field"),
    [
        ({"threadId": 7}, "threadId"),
        ({"messageId": None}, "messageId"),
        ({"title": "  "}, "title"),
        ({"title": "a\x00b"}, "title"),
        ({"title": "a\ud800"}, "title"),
        ({"threadId": "a\ud800"}, "threadId"),
        ({"messageId": "a\ud800"}, "messageId"),
        ({"scope": "team"}, "scope"),
        ({"mode": "frozen"}, "mode"),
        ({"mode": None}, "mode"),
        ({"timezone": "Mars/Base"}, "timezone"),
        ({"timezone": "../etc/passwd"}, "timezone"),
    ],
)
async def test_a_field_the_route_does_not_take_is_named(changed: Any, field: str) -> None:
    response = await send(serve(), await person("ana"), "post", "widgets/", asking(**changed))

    assert (response.status_code, read(response, "error")["field"]) == (400, field)


async def test_a_surface_the_caller_has_no_run_of_is_a_404() -> None:
    ana, bob = await person("ana"), await person("bob")
    server = serve()
    await chat(server, ana)
    await chat(server, ana, run="r2")

    async def status(user: Any, **changed: Any) -> int:
        sent = asking(mode="snapshot", **changed)
        return (await send(server, user, "post", "widgets/", sent)).status_code

    assert await status(bob) == 404
    assert await status(ana, threadId="other") == 404
    assert await status(ana, messageId="a2ui-surface-none") == 404
    assert await status(ana, messageId="a2ui-surface-") == 404
    assert await status(ana, messageId="draw-1") == 404
    assert await status(ana, messageId="a2ui-surface-call-1") == 404
    assert await status(ana) == 201


async def test_a_run_whose_snapshot_is_gone_or_paints_no_surface_is_a_404(monkeypatch: Any) -> None:
    ana, server = await person("ana"), serve()
    await chat(server, ana)
    part = ToolReturnPart("render_a2ui", "Rendered", "draw-1")
    other = a2ui_activity([{}], message_id="a2ui-surface-other")
    kept: list[Any] = [
        None,
        SimpleNamespace(messages=[ModelRequest([part])]),
        SimpleNamespace(messages=[ModelRequest([replace(part, metadata=[{"type": "X"}, other])])]),
    ]

    async def latest(self: Any, **kwargs: Any) -> Any:
        return kept.pop(0)

    monkeypatch.setattr(DefaultStepStore, "latest_snapshot", latest)
    sent = asking(mode="snapshot")

    answers = [await send(server, ana, "post", "widgets/", sent) for _ in range(3)]

    assert [answer.status_code for answer in answers] == [404, 404, 404]


async def test_a_browser_tool_the_host_names_feeds_a_recipe() -> None:
    ana = await person("ana")
    server = serve(
        model=chatting(("render_a2ui", SURFACE, "draw-1")),
        compiler=Compiler({"/total": TOTAL}).model,
        mount={"client_tools": ["read_page"]},
    )
    call = {
        "id": "page-1",
        "type": "function",
        "function": {"name": "read_page", "arguments": "{}"},
    }
    answered = '{"rows": [{"total": 30}]}'
    messages = [
        {"id": "u0", "role": "user", "content": "Read my page"},
        {"id": "a1", "role": "assistant", "toolCalls": [call]},
        {"id": "p1", "role": "tool", "toolCallId": "page-1", "content": answered},
        {"id": "u1", "role": "user", "content": "Draw it"},
    ]
    await chat(server, ana, messages=messages)

    response = await send(server, ana, "post", "widgets/", asking())

    assert response.status_code == 201, response.content
    (call,) = (await Widget.objects.aget()).recipe["calls"]
    assert (call["tool"], call["side"]) == ("read_page", "client")


async def test_a_tool_with_no_hint_feeds_a_recipe_only_where_the_host_says_it_reads() -> None:
    ana = await person("ana")
    draws = chatting(("sync_orders", {}, "call-1"), ("render_a2ui", SURFACE, "draw-1"))
    silent = serve(model=draws, compiler=Compiler({"/total": TOTAL}).model)
    named = serve(
        model=draws,
        compiler=Compiler({"/total": TOTAL}).model,
        mount={"read_only_tools": ["sync_orders"]},
    )
    await chat(silent, ana)

    refused = await send(silent, ana, "post", "widgets/", asking())
    kept = await send(named, ana, "post", "widgets/", asking())

    assert (refused.status_code, kept.status_code) == (400, 201)


async def test_a_live_save_spends_the_throttle_and_a_snapshot_does_not() -> None:
    ana = await person("ana")
    throttle = FixedWindowThrottle(max_runs=1, per_seconds=60)
    server = serve(compiler=Compiler({"/total": TOTAL}).model, mount={"throttle": throttle})
    await chat(server, ana)

    first = await send(server, ana, "post", "widgets/", asking())
    second = await send(server, ana, "post", "widgets/", asking())
    still = await send(server, ana, "post", "widgets/", asking(mode="snapshot"))

    assert [r.status_code for r in (first, second, still)] == [201, 429, 201]
    assert int(second["Retry-After"]) > 0


async def test_a_surface_no_widget_can_hold_is_a_400_that_blames_no_key_of_the_request(
    monkeypatch: Any,
) -> None:
    ana, server = await person("ana"), serve()
    await chat(server, ana)
    painted = a2ui_activity([{"version": "1.0"}], message_id="a2ui-surface-draw-1")
    part = ToolReturnPart("render_a2ui", "Rendered", "draw-1", metadata=[painted])

    async def latest(self: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(messages=[ModelRequest([part])])

    monkeypatch.setattr(DefaultStepStore, "latest_snapshot", latest)

    response = await send(server, ana, "post", "widgets/", asking(mode="snapshot"))

    assert (response.status_code, read(response, "error").keys()) == (400, {"error"})


async def test_a_save_never_binds_a_tool_the_mounts_guard_would_ask_about() -> None:
    ana, compiler = await person("ana"), Compiler({"/total": TOTAL})
    await chat(serve(), ana)
    guard = ToolGuardConfig(enabled=True, require_approval=frozenset({"list_orders"}))
    config = build_ag_ui_config(
        a2ui_enabled=True, tool_guard=guard, widget_compiler_model=compiler.model
    )

    response = await send(serve(config=config), ana, "post", "widgets/", asking())

    assert (response.status_code, read(response, "error")["field"]) == (400, "mode")
    assert compiler.asked == 0


_NOT_1_0 = "only a surface drawn in A2UI 1.0 can be saved; this one's catalog does not declare 1.0"


def _drawn_in(declared: str | None) -> tuple[Any, dict[str, Any]]:
    """A chat's model and posted catalog for a catalog declaring ``declared``, or nothing."""
    catalog = json.loads(_CATALOG.read_text())
    catalog.pop("protocolVersion")
    if declared is not None:
        catalog["protocolVersion"] = declared
    text = {"id": "t", "component": "Text", "text": {"path": "/total"}}
    surface = SURFACE | {"components": [SURFACE["components"][0], text]}
    entry = {"description": A2UI_SCHEMA_CONTEXT_DESCRIPTION, "value": json.dumps(catalog)}
    draws = chatting(("list_orders", {}, "call-1"), ("render_a2ui", surface, "draw-1"))
    return draws, {"context": [entry]}


@pytest.mark.parametrize("declared", [None, "v0.9", "0.9"])
@pytest.mark.parametrize("mode", ["live", "snapshot"])
async def test_a_surface_drawn_in_a2ui_v0_9_is_refused_and_nothing_is_kept(
    declared: str | None, mode: str
) -> None:
    ana, compiler = await person("ana"), Compiler({"/total": TOTAL})
    drawn, posted = _drawn_in(declared)
    server = serve(model=drawn, compiler=compiler.model)
    await chat(server, ana, **posted)

    response = await send(server, ana, "post", "widgets/", asking(mode=mode))

    assert response.status_code == 400, response.content
    assert read(response, "error") == {"error": _NOT_1_0}
    assert (compiler.asked, await Widget.objects.acount()) == (0, 0)


async def test_a_refused_v0_9_save_spends_no_place_of_the_throttle() -> None:
    ana = await person("ana")
    drawn, posted = _drawn_in("v0.9")
    throttle = FixedWindowThrottle(max_runs=1, per_seconds=60)
    server = serve(
        model=drawn, compiler=Compiler({"/total": TOTAL}).model, mount={"throttle": throttle}
    )
    await chat(server, ana, **posted)
    await chat(serve(), ana, thread="t2", run="r2")

    refused = await send(server, ana, "post", "widgets/", asking())
    kept = await send(
        serve(compiler=Compiler({"/total": TOTAL}).model, mount={"throttle": throttle}),
        ana,
        "post",
        "widgets/",
        asking(threadId="t2"),
    )

    assert (refused.status_code, kept.status_code) == (400, 201)


async def test_the_policy_is_asked_early_about_a_widget_its_caller_is_saving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def only_the_saver(self: Any, request: Any, widget: Widget) -> bool:
        named = widget.title == "Orders" and widget.catalog_id == _CATALOG_ID
        content = named and bool(widget.operations)
        return widget.saved_by_id == request.user.pk and content == (request.method == "POST")

    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", only_the_saver)
    ana, server = await person("ana"), serve(compiler=Compiler({"/total": TOTAL}).model)
    await chat(server, ana)

    modes = read(await send(server, ana, "get", "widgets/"), "list")["modes"]
    response = await send(server, ana, "post", "widgets/", asking(title=" Orders "))

    assert modes["personal"] == ["live", "snapshot"]
    assert response.status_code == 201, response.content


async def test_a_snapshot_asks_the_policy_once_about_the_widget_it_keeps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[Any] = []

    def record(self: Any, request: Any, widget: Widget) -> bool:
        asked.append((widget.title, widget.catalog_id, widget.mode))
        return True

    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", record)
    ana, server = await person("ana"), serve()
    await chat(server, ana)

    response = await send(server, ana, "post", "widgets/", asking(mode="snapshot"))

    assert response.status_code == 201, response.content
    assert asked == [("Orders", _CATALOG_ID, "snapshot")]
