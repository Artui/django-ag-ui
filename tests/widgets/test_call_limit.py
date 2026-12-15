from __future__ import annotations

from typing import Any

import pytest
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured

from django_ag_ui.widgets import WidgetMount
from tests.widgetapp.models import Widget, WidgetPin
from tests.widgetapp.people import Compiler, asking, chat, chatting, person, read, send, serve

pytestmark = pytest.mark.django_db(transaction=True)
METERS = range(1, 13)
READINGS = {f"m{meter}": 7001 + meter for meter in METERS}
TEXTS = [{"id": name, "component": "Text", "text": {"@path": f"/{name}"}} for name in READINGS]
SURFACE = {
    "surfaceId": "meters",
    "components": [{"id": "root", "component": "Column", "children": [*READINGS]}, *TEXTS],
    "data": READINGS,
}
DRAWS_METERS = chatting(
    *(("read_meter", {"meter": meter}, f"call-{meter}") for meter in METERS),
    ("render_a2ui", SURFACE, "draw-1"),
)
EACH = {f"/m{meter}": f"calls.c{meter}.reading" for meter in METERS}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


async def _bound(user: Any, **mount: Any) -> list[str]:
    """The paths a live save of the twelve meters binds."""
    server = serve(model=DRAWS_METERS, compiler=Compiler(EACH, EACH, EACH).model, mount=mount)
    await chat(server, user)
    body = read(await send(server, user, "post", "widgets/", asking()), "saved")
    return [path["path"] for path in body["paths"] if path["binding"] == "bound"]


async def test_a_mount_with_a_higher_limit_binds_a_widget_that_reads_twelve_calls() -> None:
    assert await _bound(await person("ana"), call_limit=12) == sorted(EACH)
    assert len((await Widget.objects.aget()).recipe["calls"]) == 12


async def test_a_mount_that_sets_no_limit_binds_what_eight_calls_give() -> None:
    assert len(await _bound(await person("ana"))) == 8


async def test_a_widget_saved_under_a_higher_limit_still_refreshes_under_the_default() -> None:
    ana = await person("ana")
    await _bound(ana, call_limit=12)
    widget = await Widget.objects.aget()

    body = read(await send(serve(), ana, "post", f"widgets/{widget.pk}/refresh/"), "refresh")

    assert {path["path"][1:]: path.get("value") for path in body["paths"]} == READINGS


@pytest.mark.parametrize("limit", [-1, 0, 51])
def test_a_limit_out_of_range_is_refused_when_the_mount_is_built(limit: int) -> None:
    with pytest.raises(ImproperlyConfigured, match="from 1 to 50"):
        WidgetMount(model=Widget, pins=WidgetPin, call_limit=limit)


@pytest.mark.parametrize("limit", [1, 50])
def test_each_end_of_the_range_is_a_limit_a_mount_may_have(limit: int) -> None:
    assert WidgetMount(model=Widget, pins=WidgetPin, call_limit=limit).call_limit == limit
