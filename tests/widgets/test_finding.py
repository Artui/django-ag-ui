from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.core.cache import cache
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredSnapshot
from pydantic_ai.messages import ModelRequest, ToolCallPart, ToolReturnPart

from django_ag_ui.agent.a2ui_activity import a2ui_activity
from tests.widgetapp.models import Widget
from tests.widgetapp.people import DATA, SURFACE, asking, chat, chatting, person, send, serve

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def _operations(total: int) -> list[dict[str, Any]]:
    surface = {"surfaceId": "orders", "catalogId": "cat", "components": []}
    value = {"updateDataModel": {"surfaceId": "orders", "value": {"total": total}}}
    return [{"version": "1.0", "createSurface": surface}, {"version": "1.0"} | value]


def _return(call_id: str, total: int, message_id: str, **activity: Any) -> ToolReturnPart:
    painted = a2ui_activity(_operations(total), message_id=message_id).model_copy(update=activity)
    return ToolReturnPart("render_a2ui", "Rendered", call_id, metadata=[painted])


def _holding(monkeypatch: pytest.MonkeyPatch, *parts: Any) -> None:
    async def latest(self: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(messages=[ModelRequest(list(parts))])

    monkeypatch.setattr(DefaultStepStore, "latest_snapshot", latest)


async def _saved_total(server: Any, user: Any, **changed: Any) -> int | None:
    response = await send(server, user, "post", "widgets/", asking(mode="snapshot", **changed))
    if response.status_code != 201:
        return None
    return (await Widget.objects.aget()).operations[-1]["updateDataModel"]["value"]["total"]


async def test_the_newest_run_that_drew_the_call_id_wins() -> None:
    ana = await person("ana")
    older = chatting(("render_a2ui", SURFACE | {"data": DATA | {"total": 1}}, "draw-1"))
    newer = chatting(("render_a2ui", SURFACE | {"data": DATA | {"total": 2}}, "draw-1"))
    await chat(serve(model=older), ana, run="r1")
    await chat(serve(model=newer), ana, run="r2")

    assert await _saved_total(serve(), ana) == 2


async def test_a_later_run_that_drew_nothing_does_not_hide_an_earlier_surface() -> None:
    ana = await person("ana")
    await chat(serve(), ana, run="r1")
    await chat(serve(model=chatting()), ana, run="r2")

    assert await _saved_total(serve(), ana) == DATA["total"]


async def test_a_thread_with_no_run_has_no_surface_to_save() -> None:
    ana = await person("ana")
    await chat(serve(), ana)

    assert await _saved_total(serve(), ana, threadId="t9") is None


async def test_a_surface_from_a_run_that_was_interrupted_can_be_saved() -> None:
    ana = await person("ana")
    await chat(serve(), ana)
    await StoredSnapshot.objects.filter(run_id="r1").aupdate(state="interrupted")

    assert await _saved_total(serve(), ana) == DATA["total"]


async def test_only_the_return_of_the_named_call_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    ana = await person("ana")
    await chat(serve(), ana)
    wanted = "a2ui-surface-draw-1"
    call = ToolCallPart("render_a2ui", {}, "draw-1")
    _holding(monkeypatch, call, _return("other", 1, wanted), _return("draw-1", 2, wanted))

    assert await _saved_total(serve(), ana) == 2


async def test_a_call_id_drawn_twice_in_one_run_is_the_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, server = await person("ana"), serve()
    await chat(server, ana)
    wanted = "a2ui-surface-draw-1"
    _holding(monkeypatch, _return("draw-1", 1, wanted), _return("draw-1", 2, wanted))

    assert await _saved_total(server, ana) == 2


@pytest.mark.parametrize(
    ("message_id", "call_id"),
    [("a2ui-surface-", ""), ("draw-1", "draw-1"), ("a2ui-surface-x", "y")],
)
async def test_a_message_id_that_is_not_a_prefixed_call_id_finds_nothing(
    monkeypatch: pytest.MonkeyPatch, message_id: str, call_id: str
) -> None:
    ana, server = await person("ana"), serve()
    await chat(server, ana)

    async def events(self: Any, **kwargs: Any) -> Any:
        return [SimpleNamespace(tool_call_id=call_id)]

    monkeypatch.setattr(DefaultStepStore, "list_events", events)
    _holding(monkeypatch, _return(call_id, 5, message_id))

    assert await _saved_total(server, ana, messageId=message_id) is None


async def test_an_activity_of_another_type_is_not_a_surface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, server = await person("ana"), serve()
    await chat(server, ana)
    _holding(monkeypatch, _return("draw-1", 5, "a2ui-surface-draw-1", activity_type="other"))

    assert await _saved_total(server, ana) is None
