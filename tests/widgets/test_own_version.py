from __future__ import annotations

import json
from typing import Any

import pytest
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_ag_ui.widgets import widget_reader, widget_updater
from tests.widgetapp.models import OwnerWidgetPolicy, Widget
from tests.widgetapp.people import SURFACE, Orders, asking, person, read, saved, send, serve
from tests.widgets.test_updating import (
    BOUND,
    LISTING,
    READING,
    Chat,
    cards,
    results,
    steps,
    stored,
)

pytestmark = pytest.mark.django_db(transaction=True)
# What only the maker may see; a UUID or a timestamp cannot hold it by chance.
SECRET = -987654321012345
OWN = "as a widget of their own"


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


async def reading(user: Any, widget: Any, include: str = "both", **posted: Any) -> dict[str, Any]:
    """What ``read_widget`` answers ``user`` in a chat about ``widget``."""
    return json.loads(results(await Chat(user, widget, READING).ask(include, **posted))["w-1"])


def rights(answer: dict[str, Any]) -> dict[str, Any]:
    return {key: answer[key] for key in ("mayChange", "maySaveOwn") if key in answer}


@pytest.mark.parametrize("mode", ["live", "snapshot"])
async def test_who_may_not_change_a_shared_widget_saves_the_new_drawing_as_their_own(
    mode: str,
) -> None:
    ana, bob, orders = await person("ana"), await person("bob"), Orders()
    orders.rows["bob"] = [4, 5]
    content = {"recipe": BOUND} if mode == "live" else {"recipe": None, "mode": "snapshot"}
    shared = await saved(ana, {"total": SECRET}, scope="shared", **content)
    before = await stored(shared)
    drawn = ("render_a2ui", SURFACE | {"data": {"title": "Mine", "total": 9}}, "draw-1")
    talk = Chat(bob, shared, READING, LISTING, drawn, orders=orders)

    asked = await talk.ask()
    made = read(await send(talk.server, bob, "post", "widgets/", asking(mode=mode)), "saved")

    assert rights(json.loads(results(asked)["w-1"])) == {"mayChange": False, "maySaveOwn": True}
    assert all("update_widget" not in offered for offered in talk.offered)
    row = await Widget.objects.aget(pk=made["id"])
    assert (row.owner_id, row.saved_by_id, row.scope) == (bob.pk, bob.pk, "personal")
    assert row.operations[-1]["updateDataModel"]["value"] == {"title": "Mine", "total": 9}
    assert str(SECRET) not in json.dumps([row.operations, row.recipe, row.actions])
    assert await stored(shared) == before


async def test_the_reading_says_nothing_of_rights_to_who_may_change_the_widget() -> None:
    ana = await person("ana")

    assert rights(await reading(ana, await saved(ana))) == {}


async def test_who_may_save_nothing_is_not_told_of_a_widget_of_their_own() -> None:
    guest = await person("guest", last_name="guests")

    answer = await reading(guest, await saved(guest))

    assert rights(answer) == {"mayChange": False, "maySaveOwn": False}


@pytest.mark.parametrize("include", ["widget", "everything"])
async def test_a_reading_of_more_than_the_data_says_what_they_may_not_do(include: str) -> None:
    ana, bob = await person("ana"), await person("bob")
    shared = await saved(ana, {"total": 30}, scope="shared", recipe=BOUND)

    answer = await reading(bob, shared, include)

    assert rights(answer) == {"mayChange": False, "maySaveOwn": True}


async def test_a_reading_of_the_data_alone_asks_nobody_who_may_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, bob, asked = await person("ana"), await person("bob"), []
    shared = await saved(ana, {"total": 30}, scope="shared", recipe=BOUND)
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda *given: asked.append(given))

    assert rights(await reading(bob, shared, "data")) == {}
    assert asked == []


@pytest.mark.parametrize("denied", ["the saved widget", "a new one"])
async def test_a_policy_that_denies_a_write_by_raising_ends_no_reading(
    monkeypatch: pytest.MonkeyPatch, denied: str
) -> None:
    ana = await person("ana")
    widget = await saved(ana)

    def can_write(self: Any, request: Any, asked: Any) -> bool:
        if (asked.pk is None) is (denied == "a new one"):
            raise PermissionDenied("a reason the agent must not see")
        return asked.pk is None

    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", can_write)
    answer = await reading(ana, widget)

    assert rights(answer) == {"mayChange": False, "maySaveOwn": denied == "the saved widget"}
    assert "a reason" not in json.dumps(answer)


@pytest.mark.parametrize("fails", ["the saved widget", "a new one"])
async def test_rights_that_cannot_be_read_leave_the_reading_whole(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, fails: str
) -> None:
    ana, asked_saved = await person("ana"), []
    widget = await saved(ana)
    whole = await reading(ana, widget)

    def can_write(self: Any, request: Any, asked: Any) -> bool:
        if asked.pk is not None:
            asked_saved.append(asked)
        # The saved widget is asked about to offer the update first, and by the reading second.
        if (asked.pk is None and fails == "a new one") or (
            len(asked_saved) == 2 and fails == "the saved widget"
        ):
            raise ValueError("a reason nobody else may see")
        return False

    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", can_write)

    assert await reading(ana, widget, thread="t2", run="r2") == whole
    (logged,) = [r.getMessage() for r in caplog.records if r.name == widget_reader.__name__]
    assert str(widget.pk) in logged and "ValueError" in logged
    assert "a reason" not in caplog.text


async def test_a_refusal_is_plain_where_their_own_rights_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    ana = await person("ana")
    widget = await saved(ana, {"total": 30}, scope="shared", recipe=BOUND)
    talk = Chat(ana, widget, *steps(widget))
    assert len(cards(await talk.ask())) == 1
    before = await stored(widget)

    def can_write(self: Any, request: Any, asked: Any) -> bool:
        if asked.pk is None:
            raise ValueError("a reason nobody else may see")
        return False

    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", can_write)
    said = results(await talk.answer())["u-1"]

    assert said == "The person you are talking to may not change this widget."
    assert await stored(widget) == before
    (logged,) = [r.getMessage() for r in caplog.records if r.name == widget_updater.__name__]
    assert str(widget.pk) in logged and "ValueError" in logged
    assert "a reason" not in caplog.text


@pytest.mark.parametrize("may_save", [True, False])
async def test_a_refused_update_says_whether_the_drawing_can_be_saved_as_their_own(
    monkeypatch: pytest.MonkeyPatch, may_save: bool
) -> None:
    ana = await person("ana")
    widget = await saved(ana, {"total": 30}, scope="shared", recipe=BOUND)
    talk = Chat(ana, widget, *steps(widget))
    assert len(cards(await talk.ask())) == 1
    before = await stored(widget)

    monkeypatch.setattr(
        OwnerWidgetPolicy, "can_write", lambda self, request, asked: may_save and asked.pk is None
    )
    said = results(await talk.answer())["u-1"]

    assert "may not change this widget" in said
    assert (OWN in said) is may_save
    assert await stored(widget) == before


async def test_the_description_says_what_to_do_for_who_may_not_change_the_widget() -> None:
    ana, described = await person("ana"), []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        described.extend(t.description for t in info.function_tools if t.name == "read_widget")
        yield "Here it is."

    talk = Chat(ana, await saved(ana))
    talk.server = serve(model=FunctionModel(stream_function=stream))
    await talk.ask()

    (text,) = described
    order = ["`mayChange`", "`maySaveOwn`", "data tools", "`render_a2ui`", OWN]
    told = text[text.index("`mayChange`") :]
    assert [told.index(step) for step in order] == sorted(told.index(step) for step in order)
