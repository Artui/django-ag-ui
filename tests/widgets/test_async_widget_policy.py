from __future__ import annotations

import gc
import json
from typing import Any

import pytest

from tests.widgetapp.models import OwnerWidgetPolicy, Widget
from tests.widgetapp.people import (
    DRAWS,
    TOTAL,
    asking,
    chat,
    person,
    read,
    reads,
    recipe,
    saved,
    send,
    serve,
)

pytestmark = pytest.mark.django_db(transaction=True)
BOUND = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
SNAPSHOT: dict[str, Any] = {"mode": "snapshot", "recipe": None}


async def _yes(self: Any, request: Any, widget: Widget) -> bool:
    return True


@pytest.fixture(autouse=True)
def _every_coroutine_is_closed(recwarn: pytest.WarningsRecorder) -> Any:
    yield
    gc.collect()
    assert not [w for w in recwarn if "never awaited" in str(w.message)]


async def _list(user: Any) -> dict[str, Any]:
    return read(await send(serve(), user, "get", "widgets/"), "list")


async def test_an_async_can_write_offers_nothing_and_admits_no_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, server = await person("ana"), serve(model=DRAWS)
    await chat(server, ana)
    widget = await saved(ana, {"total": 1}, recipe=BOUND)
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", _yes)

    body = await _list(ana)
    deleted = await send(server, ana, "delete", f"widgets/{widget.pk}/")
    made = await send(server, ana, "post", "widgets/", asking(mode="snapshot"))

    (row,) = body["widgets"]
    assert (row["scopes"], row["deletable"]) == ([], False)
    assert body["modes"] == {"personal": [], "shared": []}
    assert (deleted.status_code, made.status_code) == (403, 403)
    assert await Widget.objects.acount() == 1


async def test_an_async_answer_about_the_shared_widget_offers_no_share(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def can_write(self: Any, request: Any, widget: Widget) -> Any:
        return _yes(self, request, widget) if widget.scope == "shared" else True

    ana = await person("ana")
    await saved(ana, {"total": 1}, recipe=BOUND)
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", can_write)

    (row,) = (await _list(ana))["widgets"]
    assert (row["scopes"], row["deletable"]) == ([], True)


async def test_an_async_allows_shared_snapshot_offers_no_shared_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    await saved(ana, **SNAPSHOT)
    monkeypatch.setattr(OwnerWidgetPolicy, "allows_shared_snapshot", _yes)

    body = await _list(ana)

    assert body["widgets"][0]["scopes"] == []
    assert body["modes"] == {"personal": ["live", "snapshot"], "shared": ["live"]}


async def test_an_async_keeps_viewer_offers_no_taking_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    widget = await saved(ana, {"total": 1}, recipe=BOUND, scope="shared")
    assert (await _list(ana))["widgets"][0]["scopes"] == ["personal"]
    monkeypatch.setattr(OwnerWidgetPolicy, "keeps_viewer", _yes)

    assert (await _list(ana))["widgets"][0]["scopes"] == []
    sent = {"data": json.dumps({"scope": "personal"}), "content_type": "application/json"}
    moved = await send(serve(), ana, "patch", f"widgets/{widget.pk}/", **sent)
    assert moved.status_code == 400
