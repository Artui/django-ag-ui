from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents import Managed

from django_ag_ui.skills import managed_entry as managed_entry_module
from tests.widgetapp.models import OwnerWidgetPolicy, Widget
from tests.widgetapp.people import TOTAL, person, read, reads, recipe, saved, send, serve
from tests.widgets.test_own_version import reading

pytestmark = pytest.mark.django_db(transaction=True)
BOUND = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})


def _managed(self: Any, request: Any, row: Widget) -> Managed | None:
    """A shared widget is the vendor's, and a personal one is nobody's."""
    return Managed(by="Northwind") if row.scope == "shared" else None


async def _rows(user: Any) -> dict[int, dict[str, Any]]:
    body = read(await send(serve(), user, "get", "widgets/"), "list")
    return {int(row["id"]): row for row in body["widgets"]}


async def _fetch(user: Any, widget: Widget) -> dict[str, Any]:
    return read(await send(serve(), user, "get", f"widgets/{widget.pk}/"), "detail")


async def test_a_row_and_a_fetch_say_who_manages_the_widget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(OwnerWidgetPolicy, "managed", _managed)
    ana, bob = await person("ana"), await person("bob")
    sent = await saved(ana, {"total": 1}, recipe=BOUND, scope="shared")
    own = await saved(bob, {"total": 1}, recipe=BOUND)

    rows = await _rows(bob)

    assert rows[sent.pk]["managed"] == {"by": "Northwind"}
    assert (await _fetch(bob, sent))["managed"] == {"by": "Northwind"}
    assert "managed" not in rows[own.pk]
    assert "managed" not in await _fetch(bob, own)


async def test_the_label_changes_no_right(monkeypatch: pytest.MonkeyPatch) -> None:
    ana, bob = await person("ana"), await person("bob")
    await saved(ana, {"total": 1}, recipe=BOUND, scope="shared")
    before = [await _rows(user) for user in (ana, bob)]
    monkeypatch.setattr(OwnerWidgetPolicy, "managed", _managed)

    after = [await _rows(user) for user in (ana, bob)]

    assert all(row.pop("managed") for rows in after for row in rows.values())
    assert after == before


async def test_a_policy_with_the_default_hook_labels_nothing() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    assert "managed" not in (await _rows(ana))[widget.pk]


async def test_a_hook_that_fails_costs_only_the_label(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fails(self: Any, request: Any, row: Widget) -> Managed:
        raise LookupError("a reason nobody else may see")

    ana = await person("ana")
    widget = await saved(ana)
    monkeypatch.setattr(OwnerWidgetPolicy, "managed", fails)

    assert "managed" not in (await _rows(ana))[widget.pk]
    (logged,) = [r.getMessage() for r in caplog.records if r.name == managed_entry_module.__name__]
    assert str(widget.pk) in logged and "LookupError" in logged
    assert "a reason" not in caplog.text


async def test_the_agent_is_not_told_who_manages_the_widget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[Any] = []
    monkeypatch.setattr(OwnerWidgetPolicy, "managed", lambda _, __, row: asked.append(row))
    ana = await person("ana")

    assert "managed" not in await reading(ana, await saved(ana))
    assert asked == []
