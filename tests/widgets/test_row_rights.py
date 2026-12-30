from __future__ import annotations

import json
from collections import Counter
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.db import connections
from django.test.utils import CaptureQueriesContext
from django_spec_agents.widgets.recipe import RecipeError

from tests.widgetapp.models import OwnerWidgetPolicy, Widget
from tests.widgetapp.people import TOTAL, person, read, reads, recipe, saved, send, serve

pytestmark = pytest.mark.django_db(transaction=True)
BOUND = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
WHOLE = {"data": {"total": 1}, "recipe": BOUND}
SNAPSHOT = {"mode": "snapshot", "recipe": None}


async def _rows(server: Any, user: Any) -> dict[int, dict[str, Any]]:
    body = read(await send(server, user, "get", "widgets/"), "list")
    return {int(row["id"]): row for row in body["widgets"]}


async def _delete(server: Any, user: Any, widget: Widget) -> int:
    return (await send(server, user, "delete", f"widgets/{widget.pk}/")).status_code


async def _share(server: Any, user: Any, widget: Widget) -> Any:
    sent = {"data": json.dumps({"scope": "shared"}), "content_type": "application/json"}
    return await send(server, user, "patch", f"widgets/{widget.pk}/", **sent)


async def _one_of_each(owner: Any) -> list[Widget]:
    """In both scopes: whole, frozen, a snapshot, and one with a recipe no release reads."""
    made = []
    for scope in ("personal", "shared"):
        kinds: list[dict[str, Any]] = [WHOLE, WHOLE, SNAPSHOT, WHOLE]
        kept = [await saved(owner, **kind, scope=scope) for kind in kinds]
        frozen = {"recipe": recipe(*BOUND["calls"], paths={}, frozen=("/total",))}
        await Widget.objects.filter(pk=kept[1].pk).aupdate(**frozen)
        await Widget.objects.filter(pk=kept[3].pk).aupdate(recipe=BOUND | {"version": 99})
        made += kept
    return made


async def test_a_row_says_whether_this_viewer_may_delete_the_widget() -> None:
    ana, bob, server = await person("ana"), await person("bob"), serve()
    widget = await saved(ana, **WHOLE, scope="shared")

    told = [(await _rows(server, user))[widget.pk]["deletable"] for user in (bob, ana)]
    answers = [await _delete(server, user, widget) for user in (bob, ana)]

    assert (told, answers) == ([False, True], [403, 204])


@pytest.mark.parametrize("written", ["personal", "shared"])
async def test_deletable_is_the_policys_answer_about_the_widget_as_it_is(
    monkeypatch: pytest.MonkeyPatch, written: str
) -> None:
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda _, __, held: held.scope == written)
    ana, server = await person("ana"), serve()
    widgets = await _one_of_each(ana)

    rows = await _rows(server, ana)
    answers = {widget.pk: await _delete(server, ana, widget) for widget in widgets}

    told = {pk: row["deletable"] for pk, row in rows.items()}
    assert told == {widget.pk: widget.scope == written for widget in widgets}
    assert told == {pk: status == 204 for pk, status in answers.items()}


async def test_a_policy_that_answers_with_an_object_still_gives_a_boolean(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda _, __, held: held.title)
    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE)

    assert (await _rows(server, ana))[widget.pk]["deletable"] is True


async def test_a_policy_that_reads_the_recipe_keeps_its_list_beside_an_unreadable_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda _, __, held: held.get_recipe())
    ana, server = await person("ana"), serve()
    whole, unreadable = await saved(ana, **WHOLE), await saved(ana, **WHOLE)
    await Widget.objects.filter(pk=unreadable.pk).aupdate(recipe=BOUND | {"version": 99})

    rows = await _rows(server, ana)

    told = {pk: (row["scopes"], row["deletable"]) for pk, row in rows.items()}
    assert told == {whole.pk: (["shared"], True), unreadable.pk: ([], False)}
    assert "shareRefused" not in rows[unreadable.pk]
    with pytest.raises(RecipeError):
        await _delete(server, ana, unreadable)


@pytest.mark.parametrize(
    ("version", "error"), [(1, RecipeError("malformed", "own")), (99, ValueError("bug"))]
)
async def test_any_other_error_of_the_policy_still_fails_the_list(
    monkeypatch: pytest.MonkeyPatch, version: int, error: Exception
) -> None:
    def fail(self: Any, request: Any, widget: Widget) -> bool:
        if widget.pk is None:
            return True
        raise error

    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE)
    await Widget.objects.filter(pk=widget.pk).aupdate(recipe=BOUND | {"version": version})
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", fail)

    with pytest.raises(type(error), match=str(error.args[-1])):
        await _rows(server, ana)


async def test_a_recipe_error_about_a_snapshot_still_fails_the_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(self: Any, request: Any, widget: Widget) -> bool:
        if widget.pk is None:
            return True
        raise RecipeError("malformed", "own")

    ana, server = await person("ana"), serve()
    widget = await saved(ana, **WHOLE)
    await Widget.objects.filter(pk=widget.pk).aupdate(mode="snapshot", recipe=None)
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", fail)

    with pytest.raises(RecipeError, match="own"):
        await _rows(server, ana)


async def test_a_row_names_the_frozen_path_that_alone_keeps_the_widget_personal() -> None:
    ana, server = await person("ana"), serve()
    frozen, whole = await saved(ana), await saved(ana, **WHOLE)

    rows = await _rows(server, ana)
    refused = await _share(server, ana, frozen)

    assert (rows[frozen.pk]["scopes"], rows[frozen.pk]["shareRefused"]) == ([], "frozen_path")
    assert "shareRefused" not in rows[whole.pk]
    assert (refused.status_code, read(refused, "error")["reason"]) == (400, "frozen_path")


async def test_no_widget_but_a_personal_live_one_that_froze_a_path_names_one() -> None:
    ana, server = await person("ana"), serve()
    widgets = await _one_of_each(ana)

    rows = await _rows(server, ana)

    assert [pk for pk, row in rows.items() if "shareRefused" in row] == [widgets[1].pk]


@pytest.mark.parametrize("written", ["personal", "shared", "neither"])
async def test_who_could_not_share_a_widget_anyway_is_told_nothing_of_its_frozen_path(
    monkeypatch: pytest.MonkeyPatch, written: str
) -> None:
    ana, server = await person("ana"), serve()
    frozen = await saved(ana)
    assert "shareRefused" in (await _rows(server, ana))[frozen.pk]
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda _, __, held: held.scope == written)

    row = (await _rows(server, ana))[frozen.pk]

    assert row["scopes"] == []
    assert "shareRefused" not in row
    assert (await _share(server, ana, frozen)).status_code == 403


async def test_the_policy_is_asked_each_question_about_a_row_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: Counter[tuple[int, str]] = Counter()

    def record(self: Any, request: Any, widget: Widget) -> bool:
        if widget.pk is not None:
            asked[widget.pk, widget.scope] += 1
        return True

    ana, server = await person("ana"), serve()
    widgets = await _one_of_each(ana)
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", record)

    await _rows(server, ana)

    as_it_is = {(widget.pk, widget.scope) for widget in widgets}
    as_shared = {(widget.pk, "shared") for widget in widgets[:3]}
    assert asked == dict.fromkeys(as_it_is | as_shared, 1)


async def test_a_longer_list_takes_no_more_queries() -> None:
    ana, server = await person("ana"), serve()

    async def queries() -> int:
        seen = CaptureQueriesContext(await sync_to_async(connections.__getitem__)("default"))
        await sync_to_async(seen.__enter__)()
        await _rows(server, ana)
        await sync_to_async(seen.__exit__)(None, None, None)
        return len(seen)

    await _one_of_each(ana)
    few = await queries()
    for _ in range(3):
        await _one_of_each(ana)

    assert len(await _rows(server, ana)) == 32
    assert (few > 0, await queries()) == (True, few)
