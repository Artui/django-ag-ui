from __future__ import annotations

from typing import Any

import pytest
from django.apps import apps
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore

from tests.widgetapp.models import Widget
from tests.widgetapp.people import (
    SURFACE,
    TOTAL,
    WITH_BUTTONS,
    Compiler,
    Orders,
    asking,
    chat,
    chatting,
    person,
    read,
    send,
    serve,
    shown,
)

pytestmark = pytest.mark.django_db(transaction=True)
MOUNT = {"action_tools": ["set_status"]}
PROPOSED = {
    "action": "mark_paid",
    "tool": "set_status",
    "fixed": [{"argument": "status", "value": "paid"}],
    "context": [{"argument": "order", "key": "order"}],
}
CLICK = {
    "name": "mark_paid",
    "surfaceId": "orders",
    "sourceComponentId": "pay",
    "timestamp": "2026-12-14T09:00:00Z",
    "context": {"order": 7},
}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


async def _forget_the_chat() -> None:
    for model in apps.get_models():
        if model.__module__ == "django_spec_agents.contrib.store.models":
            await model.objects.all().adelete()
    cache.clear()


async def _open(server: Any, user: Any, id: str) -> Any:
    return read(await send(server, user, "get", f"widgets/{id}/"), "detail")


async def test_a_saved_widget_outlives_its_conversation() -> None:
    ana, orders = await person("ana"), Orders()
    drawing = chatting(("list_orders", {}, "call-1"), ("render_a2ui", WITH_BUTTONS, "draw-1"))
    compiler = Compiler({"/total": TOTAL}, binds=[PROPOSED])
    store = DefaultConversationStore()
    server = serve(
        orders, model=drawing, compiler=compiler.model, mount=MOUNT, conversation_store=store
    )
    await chat(server, ana)
    live = read(await send(server, ana, "post", "widgets/", asking()), "saved")
    snapshot = read(await send(server, ana, "post", "widgets/", asking(mode="snapshot")), "saved")

    gone = await send(server, ana, "delete", "threads/t1/")
    await _forget_the_chat()
    resaved = await send(server, ana, "post", "widgets/", asking())
    again = Orders()
    again.rows["ana"] = [1, 2]
    later = serve(again, mount=MOUNT)
    listed = read(await send(later, ana, "get", "widgets/"), "list")
    opened = [await _open(later, ana, w["id"]) for w in (live, snapshot)]
    refreshed = read(await send(later, ana, "post", f"widgets/{live['id']}/refresh/"), "refresh")
    path = f"widgets/{live['id']}/actions/"
    asked = read(await send(later, ana, "post", path, CLICK), "actioned")
    agreed = CLICK | {"consent": asked["consent"]["token"]}
    run = read(await send(later, ana, "post", path, agreed), "actioned")

    assert (gone.status_code, resaved.status_code) == (204, 404)
    assert {w["id"] for w in listed["widgets"]} == {live["id"], snapshot["id"]}
    assert [(d["mode"], shown(d)["total"]) for d in opened] == [("live", 30), ("snapshot", 30)]
    assert refreshed == {"paths": [{"path": "/total", "status": "ok", "value": 3}]}
    assert shown(await _open(later, ana, live["id"]))["total"] == 3
    assert (asked["status"], run) == ("consent", {"status": "ok"})
    assert again.written == [("ana", 7, "paid")]
    assert await Widget.objects.acount() == 2


async def _upload(server: Any, user: Any) -> str:
    sent = SimpleUploadedFile("chart.png", b"png-bytes", content_type="image/png")
    body = read(await send(server, user, "post", "attachments/", data={"file": sent}))
    return str(body["id"])


async def _quoting(server: Any, user: Any, file: str, thread: str) -> None:
    quoted = [{"id": "u", "role": "user", "content": "Look", "attachments": [{"id": file}]}]
    await chat(server, user, thread=thread, run=f"r-{thread}", messages=quoted)


async def _saved_showing_a_file(others: bool) -> tuple[Any, Any, str, str]:
    ana = await person("ana")
    options = {"conversation_store": DefaultConversationStore()}
    options |= {"attachment_store": DefaultAttachmentStore()}
    file = await _upload(serve(**options), ana)
    address = f"attachments/{file}/"
    shown_file = {"component": "Image", "id": "i", "url": address}
    drawn = SURFACE | {"components": [*SURFACE["components"], shown_file]}
    drawing = chatting(("list_orders", {}, "call-1"), ("render_a2ui", drawn, "draw-1"))
    server = serve(model=drawing, **options)
    await _quoting(server, ana, file, "t1")
    if others:
        await _quoting(server, ana, file, "t2")
    widget = read(await send(server, ana, "post", "widgets/", asking(mode="snapshot")), "saved")
    return server, ana, str(widget["id"]), address


@pytest.mark.parametrize("others", [False, True], ids=["only that chat", "another chat too"])
async def test_a_file_a_saved_widget_shows_outlives_the_conversation_that_quoted_it(
    others: bool,
) -> None:
    server, ana, widget, address = await _saved_showing_a_file(others)

    await send(server, ana, "delete", "threads/t1/")
    opened = await _open(server, ana, widget)
    image = await send(server, ana, "get", address)

    components = opened["operations"][1]["updateComponents"]["components"]
    assert components[-1]["url"] == address
    assert image.status_code == 200


@pytest.mark.parametrize(("others", "served"), [(False, 404), (True, 200)])
async def test_deleting_the_widget_deletes_a_file_nothing_else_uses(
    others: bool, served: int
) -> None:
    server, ana, widget, address = await _saved_showing_a_file(others)
    await send(server, ana, "delete", "threads/t1/")

    deleted = await send(server, ana, "delete", f"widgets/{widget}/")
    image = await send(server, ana, "get", address)

    assert (deleted.status_code, image.status_code) == (204, served)
