from __future__ import annotations

import json
from typing import Any

import pytest
from django.core.cache import cache, caches
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore

from django_ag_ui.agent.resource_invalidation import INVALIDATE_EVENT_NAME
from django_ag_ui.widgets import widget_updater
from django_ag_ui.widgets.widget_refresher import WidgetRefresher
from tests.widgetapp.models import OwnerWidgetPolicy, Widget
from tests.widgetapp.people import TOTAL, person, saved, send
from tests.widgets.test_updating import (
    KEEPS_RUNS,
    Chat,
    Meanwhile,
    events,
    results,
    steps,
    stored,
    updating,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def announced(frames: str) -> list[dict[str, Any]]:
    return [e["value"] for e in events(frames) if e.get("name") == INVALIDATE_EVENT_NAME]


@pytest.mark.parametrize("way", ["posted", "loaded"])
@pytest.mark.parametrize("keeps", [False, True], ids=["steps alone", "every store"])
async def test_an_approved_update_names_the_widget_and_the_list_once(way: str, keeps: bool) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget), **(KEEPS_RUNS if keeps else {}))

    asked = await talk.ask()
    answered = await talk.answer(way=way)

    assert announced(asked) == []
    assert announced(answered) == [
        {"keys": ["widgets", f"widgets/{widget.pk}"], "reason": "widget_updated"}
    ]


@pytest.mark.parametrize(
    "why", ["denied", "edited", "no right", "moved", "moved meanwhile", "undone"]
)
async def test_an_update_that_writes_nothing_announces_nothing(
    monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    class Failing(DefaultAttachmentStore):
        def keep_for_widget(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("no room")

    async def move() -> None:
        await Widget.objects.filter(pk=widget.pk).aupdate(version=2)

    ana = await person("ana")
    widget = await saved(ana)
    options: dict[str, Any] = {"attachment_store": Failing()} if why == "undone" else KEEPS_RUNS
    if why == "moved meanwhile":
        options = {"compiler": Meanwhile(move, {"/total": TOTAL})}
    talk = Chat(ana, widget, *steps(widget), **options)
    await talk.ask()

    if why == "moved":
        await move()
    if why == "no right":
        monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda *asked: False)
    payload: dict[str, Any] = {"approved": why != "denied"}
    if why == "edited":
        payload["editedArgs"] = updating(widget)[1] | {"title": "Mine"}
    answered = await talk.answer(payload=payload)

    assert announced(answered) == []


async def test_one_refresh_passes_right_after_an_update() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget))

    async def refresh() -> int:
        response = await send(talk.server, ana, "post", f"widgets/{widget.pk}/refresh/")
        return response.status_code

    await talk.ask()
    before = [await refresh()]
    await talk.answer()

    assert before == [429]
    assert [await refresh(), await refresh()] == [200, 429]


async def test_an_update_stored_while_the_cache_is_down_still_answers_and_announces(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget))
    await talk.ask()
    backend = type(caches["default"])
    delete = backend.adelete

    async def down(self: Any, key: str, version: Any = None) -> bool:
        if ":floor:" in key:
            raise ConnectionError("redis://user:hunter2@cache refused")
        return await delete(self, key, version)

    monkeypatch.setattr(backend, "adelete", down)
    answered = await talk.answer()

    assert (await stored(widget))["version"] == 2
    said = json.loads(results(answered)["u-1"])
    assert said == {"id": str(widget.pk), "title": widget.title, "version": 2}
    assert announced(answered) == [
        {"keys": ["widgets", f"widgets/{widget.pk}"], "reason": "widget_updated"}
    ]
    (logged,) = [r.getMessage() for r in caplog.records if r.name == widget_updater.__name__]
    assert str(widget.pk) in logged and "ConnectionError" in logged
    assert "hunter2" not in caplog.text


async def test_the_page_hears_of_it_once_the_new_version_is_stored_and_a_refresh_would_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, happened = await person("ana"), []
    widget, let_through = await saved(ana), WidgetRefresher.let_one_through

    async def noted(self: Any, request: Any, given: Any) -> None:
        await let_through(self, request, given)
        row = await Widget.objects.aget(pk=widget.pk)
        happened.append(f"a refresh of version {row.version} may pass")

    monkeypatch.setattr(WidgetRefresher, "let_one_through", noted)
    monkeypatch.setattr(
        widget_updater, "publish_invalidation", lambda *keys, reason: happened.append(reason)
    )
    talk = Chat(ana, widget, *steps(widget))
    await talk.ask()
    await talk.answer()

    assert happened == ["a refresh of version 2 may pass", "widget_updated"]
