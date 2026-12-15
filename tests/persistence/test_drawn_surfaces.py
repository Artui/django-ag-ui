from __future__ import annotations

from collections import Counter
from typing import Any

import pytest
from django.core.cache import cache
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore

from django_ag_ui import DrawnSurfaces, ThreadActivitySource
from tests.widgetapp.models import Widget
from tests.widgetapp.people import DATA, SURFACE, asking, chat, chatting, person, read, send, serve

pytestmark = pytest.mark.django_db(transaction=True)
_ID = "a2ui-surface-draw-1"


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def _server(step_store: Any = DefaultStepStore, *, restores: bool = True, **options: Any) -> Any:
    source = DrawnSurfaces(step_store) if restores else None
    stores = {"step_store": step_store, "conversation_store": DefaultConversationStore()}
    return serve(thread_activity_source=source, **stores, **options)


def _drawing(total: int, *calls: str) -> Any:
    surface = SURFACE | {"data": DATA | {"total": total}}
    return chatting(*(("render_a2ui", surface, call) for call in calls))


async def _messages(server: Any, user: Any) -> list[dict[str, Any]]:
    return read(await send(server, user, "get", "threads/t1/"))["messages"]


def _surfaces(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in messages if message["role"] == "activity"]


def _total(surface: dict[str, Any]) -> int:
    return surface["content"]["a2ui_operations"][-1]["updateDataModel"]["value"]["total"]


def _asked_after(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a client that keeps no activity posts for its next turn."""
    kept = [message for message in messages if message["role"] != "activity"]
    return [*kept, {"id": "u-next", "role": "user", "content": "and now?"}]


async def test_a_reloaded_surface_follows_its_call_and_can_be_saved() -> None:
    ana, server = await person("ana"), _server()
    await chat(server, ana)

    messages = await _messages(server, ana)

    assert [message["id"] for message in _surfaces(messages)] == [_ID]
    (surface,) = _surfaces(messages)
    assert surface["activityType"] == "a2ui-surface"
    assert messages[messages.index(surface) - 1]["toolCallId"] == "draw-1"
    body = asking(messageId=surface["id"], mode="snapshot")
    assert (await send(server, ana, "post", "widgets/", body)).status_code == 201
    assert (await Widget.objects.aget()).operations == surface["content"]["a2ui_operations"]


async def test_a_server_without_the_source_returns_the_stored_thread_alone() -> None:
    ana, server = await person("ana"), _server(restores=False)
    await chat(server, ana)

    assert _surfaces(await _messages(server, ana)) == []


async def test_a_tool_message_that_drew_nothing_returns_nothing() -> None:
    ana = await person("ana")
    server = _server(model=chatting(("list_orders", {}, "call-1")))
    await chat(server, ana)

    messages = await _messages(server, ana)

    assert [m["toolCallId"] for m in messages if m["role"] == "tool"] == ["call-1"]
    assert _surfaces(messages) == []


async def test_a_thread_of_the_same_name_gets_no_surface_of_another_person() -> None:
    ana, bob, server = await person("ana"), await person("bob"), _server()
    await chat(server, ana)
    posted = _asked_after(await _messages(server, ana))
    await chat(_server(model=chatting()), bob, run="r-bob", messages=posted)

    messages = await _messages(server, bob)

    assert "draw-1" in [m.get("toolCallId") for m in messages]
    assert _surfaces(messages) == []


async def test_a_surface_the_client_posted_back_is_returned_once() -> None:
    ana, server = await person("ana"), _server()
    await chat(server, ana)
    more = {"id": "u-r2", "role": "user", "content": "and now?"}
    posted = [*await _messages(server, ana), more]
    await chat(_server(model=chatting()), ana, run="r2", messages=posted)

    assert [m["id"] for m in _surfaces(await _messages(server, ana))] == [_ID]


async def test_a_surface_drawn_again_is_the_one_a_save_finds_at_its_first_place() -> None:
    ana, server = await person("ana"), _server()
    await chat(_server(model=_drawing(1, "draw-1")), ana, run="r1")
    posted = _asked_after(await _messages(server, ana))
    await chat(_server(model=_drawing(2, "draw-1")), ana, run="r2", messages=posted)

    messages = await _messages(server, ana)

    (surface,) = _surfaces(messages)
    assert [m["toolCallId"] for m in messages if m["role"] == "tool"] == ["draw-1", "draw-1"]
    assert messages.index(surface) < [m["id"] for m in messages].index("u-next")
    assert _total(surface) == 2
    await send(server, ana, "post", "widgets/", asking(mode="snapshot"))
    assert (await Widget.objects.aget()).operations == surface["content"]["a2ui_operations"]


async def test_a_surface_drawn_again_replaces_the_copy_the_client_posted_back() -> None:
    ana, server = await person("ana"), _server()
    await chat(_server(model=_drawing(1, "draw-1")), ana, run="r1")
    more = {"id": "u-next", "role": "user", "content": "again"}
    posted = [*await _messages(server, ana), more]
    await chat(_server(model=_drawing(2, "draw-1")), ana, run="r2", messages=posted)

    messages = await _messages(server, ana)

    (surface,) = _surfaces(messages)
    assert messages.index(surface) < [m["id"] for m in messages].index("u-next")
    assert _total(surface) == 2


class _Counting:
    """A step store factory that counts each read the stores it makes are asked for."""

    def __init__(self) -> None:
        self.reads: Counter[str] = Counter()

    def __call__(self, request: Any) -> Any:
        return _Counted(DefaultStepStore(request), self.reads)


class _Counted:
    def __init__(self, inner: DefaultStepStore, reads: Counter[str]) -> None:
        self._inner = inner
        self._reads = reads

    def __getattr__(self, name: str) -> Any:
        self._reads[name] += 1
        return getattr(self._inner, name)


async def test_the_reads_do_not_grow_with_the_tool_messages() -> None:
    reads = {}
    for name, calls in {"one": ["d1"], "four": ["d1", "d2", "d3", "d4"]}.items():
        user, counting = await person(name), _Counting()
        server = _server(counting, model=_drawing(1, *calls))
        await chat(server, user, run=f"r-{name}")
        counting.reads.clear()
        found = _surfaces(await _messages(server, user))
        assert [m["id"] for m in found] == [f"a2ui-surface-{call}" for call in calls]
        reads[name] = dict(counting.reads)

    assert reads["one"] == reads["four"]
    assert reads["one"] == {"list_runs": 1, "list_events": 1, "latest_snapshot": 1}


async def test_a_thread_with_no_tool_message_reads_no_step() -> None:
    ana, counting = await person("ana"), _Counting()
    server = _server(counting, model=chatting())
    await chat(server, ana)
    counting.reads.clear()

    assert _surfaces(await _messages(server, ana)) == []
    assert counting.reads == {}


async def test_the_read_stops_at_the_run_that_drew_the_last_surface() -> None:
    ana, counting = await person("ana"), _Counting()
    await chat(_server(model=chatting()), ana, run="r1")
    server = _server(counting, model=_drawing(1, "draw-1"))
    await chat(server, ana, run="r2")
    posted = _asked_after(await _messages(server, ana))
    await chat(_server(model=chatting()), ana, run="r3", messages=posted)
    counting.reads.clear()

    assert [m["id"] for m in _surfaces(await _messages(server, ana))] == [_ID]
    assert counting.reads == {"list_runs": 1, "list_events": 2, "latest_snapshot": 1}


def test_it_is_a_thread_activity_source() -> None:
    assert isinstance(DrawnSurfaces(DefaultStepStore), ThreadActivitySource)
