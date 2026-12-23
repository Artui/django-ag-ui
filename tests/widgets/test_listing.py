from __future__ import annotations

import datetime
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from django.db.models.signals import post_init
from django.utils import timezone
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.widgets.actions.surface_actions import surface_actions
from pydantic_ai.models.test import TestModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.widgetapp.models import OwnerWidgetPolicy, Widget, WidgetPin
from tests.widgetapp.people import TOTAL, person, read, reads, recipe, saved, send, serve

pytestmark = pytest.mark.django_db(transaction=True)
BOUND = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


async def _ids(server: Any, user: Any, query: str = "") -> list[str]:
    body = read(await send(server, user, "get", f"widgets/{query}"), "list")
    return [row["id"] for row in body["widgets"]]


async def test_the_list_is_the_policys_newest_first_and_filtered() -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    old, new = await saved(ana), await saved(ana, {"total": 1}, scope="shared", recipe=BOUND)
    await saved(bob)
    earlier = timezone.now() + datetime.timedelta(hours=1)
    await Widget.objects.filter(pk=old.pk).aupdate(created_at=earlier)
    await send(server, ana, "put", f"widgets/{new.pk}/pin/")
    one, two = str(old.pk), str(new.pk)

    assert await _ids(server, ana) == [one, two]
    assert await _ids(server, ana, "?scope=personal") == [one]
    assert await _ids(server, ana, "?scope=shared") == [two]
    assert await _ids(server, ana, "?pinned=1") == [two]
    assert await _ids(server, ana, "?scope=team&pinned=yes") == [one, two]


async def test_a_row_says_what_the_widget_is_and_a_snapshot_whose_data_it_holds() -> None:
    ana, server = await person("ana"), serve()
    live, still = await saved(ana), await saved(ana, mode="snapshot", recipe=None)
    orphan = await saved(ana, mode="snapshot", recipe=None, saved_by=None)

    body = read(await send(server, ana, "get", "widgets/"), "list")

    rows = {row["id"]: row for row in body["widgets"]}
    assert rows[str(live.pk)] == {
        "id": str(live.pk),
        "title": "Orders",
        "scope": "personal",
        "mode": "live",
        "pinned": False,
        "createdAt": live.created_at.isoformat(),
        "updatedAt": live.saved_at.isoformat(),
        "scopes": [],
        "deletable": True,
        "shareRefused": "frozen_path",
    }
    assert rows[str(still.pk)]["savedBy"] == "ana"
    assert rows[str(still.pk)]["savedAt"] == still.saved_at.isoformat()
    assert "savedBy" not in rows[str(orphan.pk)]


async def test_the_modes_offered_follow_the_policy() -> None:
    server, both = serve(), ["live", "snapshot"]

    async def modes(user: Any) -> Any:
        return read(await send(server, user, "get", "widgets/"), "list")["modes"]

    assert await modes(await person("ana")) == {"personal": both, "shared": ["live"]}
    desk = await person("desk", last_name="press")
    assert await modes(desk) == {"personal": both, "shared": both}


async def test_a_caller_the_policy_lets_write_nothing_is_offered_no_mode() -> None:
    guest = await person("guest", last_name="guests")

    body = read(await send(serve(), guest, "get", "widgets/"), "list")

    assert body["modes"] == {"personal": [], "shared": []}


async def test_the_modes_are_offered_by_a_policy_that_reads_a_widgets_buttons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    few = lambda self, request, widget: len(surface_actions(widget.operations)) < 5  # noqa: E731
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", few)

    response = await send(serve(), await person("ana"), "get", "widgets/")

    assert read(response, "list")["modes"]["personal"] == ["live", "snapshot"]


async def test_a_fetched_snapshot_is_as_it_was_saved_for_every_viewer() -> None:
    ana, bob = await person("ana"), await person("bob")
    still = await saved(ana, mode="snapshot", scope="shared", recipe=None)

    body = read(await send(serve(), bob, "get", f"widgets/{still.pk}/"), "detail")

    assert (body["operations"], body["catalogId"]) == (still.operations, "cat")
    assert body["paths"] == [{"path": "", "binding": "frozen"}]
    assert (body["savedBy"], body["pinned"]) == ("ana", False)


async def test_a_pin_is_the_viewers_own_and_repeatable() -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    widget = await saved(ana, {"total": 1}, scope="shared", recipe=BOUND)
    pin = f"widgets/{widget.pk}/pin/"

    async def pinned(user: Any) -> bool:
        return read(await send(server, user, "get", f"widgets/{widget.pk}/"), "detail")["pinned"]

    answers = [await send(server, bob, "put", pin) for _ in range(2)]
    assert (await pinned(bob), await pinned(ana)) == (True, False)
    await send(server, ana, "delete", pin)
    assert await pinned(bob)
    answers += [await send(server, bob, "delete", pin) for _ in range(2)]

    assert [answer.status_code for answer in answers] == [204] * 4
    assert not await pinned(bob)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", ""),
        ("patch", ""),
        ("delete", ""),
        ("post", "refresh/"),
        ("put", "pin/"),
        ("delete", "pin/"),
    ],
)
async def test_a_widget_the_policy_does_not_show_is_a_404(method: str, path: str) -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    hidden = await saved(ana)

    unseen = await send(server, bob, method, f"widgets/{hidden.pk}/{path}")
    unknown = await send(server, ana, method, f"widgets/nope/{path}")

    assert (unseen.status_code, unknown.status_code) == (404, 404)
    assert read(unseen, "error") == read(unknown, "error")
    assert (await Widget.objects.acount(), await WidgetPin.objects.acount()) == (1, 0)


async def test_only_who_may_write_a_widget_deletes_it() -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    widget = await saved(ana, {"total": 1}, scope="shared", recipe=BOUND)
    path = f"widgets/{widget.pk}/"
    await send(server, bob, "put", f"{path}pin/")

    refused = await send(server, bob, "delete", path)
    deleted = await send(server, ana, "delete", path)

    assert (refused.status_code, deleted.status_code) == (403, 204)
    read(refused, "error")
    assert not await Widget.objects.aexists()


_VISIBLE = OwnerWidgetPolicy.visible


async def test_fetching_one_widget_loads_one_row_of_those_the_caller_can_see() -> None:
    ana, server = await person("ana"), serve()
    rows = [await saved(ana, {"total": at}, scope="shared", recipe=BOUND) for at in range(50)]
    loaded: list[Any] = []

    def count(instance: Any, **_: Any) -> None:
        loaded.append(instance)

    post_init.connect(count, sender=Widget)
    try:
        body = read(await send(server, ana, "get", f"widgets/{rows[-1].pk}/"), "detail")
    finally:
        post_init.disconnect(count, sender=Widget)

    assert (body["id"], len(loaded)) == (str(rows[-1].pk), 1)


def _as_list(policy: OwnerWidgetPolicy, request: Any) -> Any:
    return list(_VISIBLE(policy, request))


def _sliced(policy: OwnerWidgetPolicy, request: Any) -> Any:
    return _VISIBLE(policy, request)[:100]


def _combined(policy: OwnerWidgetPolicy, request: Any) -> Any:
    mine = Widget.objects.filter(scope="personal", owner=request.user)
    return mine.union(Widget.objects.filter(scope="shared"))


@pytest.mark.parametrize("visible", [None, _as_list, _sliced, _combined])
async def test_a_policy_that_cannot_be_filtered_is_still_walked_for_the_one_widget(
    monkeypatch: pytest.MonkeyPatch, visible: Any
) -> None:
    if visible is not None:
        monkeypatch.setattr(OwnerWidgetPolicy, "visible", visible)
    ana, bob, server = await person("ana"), await person("bob"), serve()
    mine, hers = await saved(ana), await saved(bob)

    found = await send(server, ana, "get", f"widgets/{mine.pk}/")
    hidden = await send(server, ana, "get", f"widgets/{hers.pk}/")

    assert (found.status_code, hidden.status_code) == (200, 404)
    assert read(found, "detail")["id"] == str(mine.pk)


@pytest.mark.parametrize("place", [1, 2])
async def test_a_widget_a_window_function_leaves_out_of_the_list_is_a_404(
    monkeypatch: pytest.MonkeyPatch, place: int
) -> None:
    def one_of_each_owners(policy: OwnerWidgetPolicy, request: Any) -> Any:
        newest = Window(RowNumber(), partition_by=F("owner"), order_by=F("pk").desc())
        return _VISIBLE(policy, request).annotate(place=newest).filter(place=place)

    monkeypatch.setattr(OwnerWidgetPolicy, "visible", one_of_each_owners)
    ana, bob, server = await person("ana"), await person("bob"), serve()
    rows = [await saved(bob, scope="shared", mode="snapshot", recipe=None) for _ in range(2)]

    answers = [await send(server, ana, "get", f"widgets/{row.pk}/") for row in rows]

    listed = await _ids(server, ana)
    assert listed == [str(rows[-place].pk)]
    assert [str(r.pk) for r, a in zip(rows, answers, strict=True) if a.status_code == 200] == listed


@pytest.mark.parametrize("visible", [None, _as_list, _sliced, _combined])
@pytest.mark.parametrize(
    "spelled", [" {}", "0{}", "{} ", "+{}", "{}.0", "nope", "{}\x00", "9" * 40]
)
async def test_an_id_the_walk_would_not_match_by_its_text_is_a_404(
    monkeypatch: pytest.MonkeyPatch, visible: Any, spelled: str
) -> None:
    if visible is not None:
        monkeypatch.setattr(OwnerWidgetPolicy, "visible", visible)
    ana, server = await person("ana"), serve()
    widget = await saved(ana)

    answer = await send(server, ana, "get", f"widgets/{spelled.format(widget.pk)}/")

    assert answer.status_code == 404


@pytest.mark.parametrize(
    ("method", "path", "allow"),
    [
        ("put", "widgets/", "GET, POST"),
        ("post", "widgets/1/", "GET, PATCH, DELETE"),
        ("get", "widgets/1/refresh/", "POST"),
        ("get", "widgets/1/pin/", "PUT, DELETE"),
    ],
)
async def test_another_method_is_a_405(method: str, path: str, allow: str) -> None:
    response = await send(serve(), await person("ana"), method, path)

    assert (response.status_code, response["Allow"]) == (405, allow)


async def test_an_anonymous_caller_is_refused_even_on_an_open_mount() -> None:
    server = serve(require_authenticated=False)

    assert (await send(server, AnonymousUser(), "get", "widgets/")).status_code == 401


def test_a_mount_that_cannot_serve_widgets_is_refused_when_it_is_built() -> None:
    class Unruled(Widget):
        class Meta:
            app_label = "widgetapp"
            proxy = True

        @classmethod
        def widget_policy(cls) -> Any:
            return None

    with pytest.raises(ImproperlyConfigured, match="step_store="):
        serve(step_store=None)
    with pytest.raises(ImproperlyConfigured, match="Unruled.* no widget_policy"):
        serve(mount={"model": Unruled})
    with pytest.raises(ImproperlyConfigured, match="dotted path"):
        _dotted()


def _dotted() -> None:
    AGUIServer(ToolRegistry(), model=TestModel(), widgets="app.widgets.MOUNT", csrf_exempt=True)


async def test_the_recipe_model_is_the_settings_then_the_callers_then_the_mounts() -> None:
    request = SimpleNamespace(user=await person("ana"))
    mounts, callers, compilers = TestModel(), TestModel(), TestModel()
    plain = build_ag_ui_config()

    assert serve(model=mounts, config=plain)._view.recipe_model(request) is mounts
    chosen = serve(model=None, config=plain, model_for_request=lambda request: callers)
    assert chosen._view.recipe_model(request) is callers
    both = serve(compiler=compilers, model_for_request=lambda request: callers)
    assert both._view.recipe_model(request) is compilers


def test_a_factory_mount_with_no_model_for_recipes_is_refused() -> None:
    def factory(registry: Any, config: Any) -> Any:
        raise AssertionError("the mount builds no agent")

    with pytest.raises(ImproperlyConfigured, match="requires a model"):
        serve(model=None, config=build_ag_ui_config(), agent_factory=factory)
    serve(model=None, compiler=TestModel(), agent_factory=factory)


def test_the_routes_check_csrf_unless_the_mount_says_otherwise() -> None:
    def exempt(**options: Any) -> set[bool]:
        patterns = serve(**options).urls[0]
        return {p.callback.csrf_exempt for p in patterns if (p.name or "").startswith("widget")}

    assert exempt(csrf_exempt=None) == {False}
    assert exempt(csrf_exempt=True) == {True}
