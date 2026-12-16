from __future__ import annotations

import asyncio
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.cache import cache
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRun
from pydantic_ai.capabilities import CompactionThreshold, ProcessHistory
from pydantic_ai_harness.compaction import SlidingWindowCompaction

from django_ag_ui import DrawnSurfaces, ScopedStepStore, ThreadActivitySource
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


async def _messages(server: Any, user: Any, thread: str = "t1") -> list[dict[str, Any]]:
    return read(await send(server, user, "get", f"threads/{thread}/"))["messages"]


async def _fork(
    server: Any, user: Any, source: str, *, run: str, thread: str, asks: str = ""
) -> None:
    """``source`` forked into ``thread`` by a new prompt, or by an edit of the prompt ``asks``."""
    prompt = {"id": asks or f"u-{run}", "role": "user", "content": "and now?"}
    body = {"threadId": thread, "runId": run, "state": {}, "messages": [prompt]}
    body |= {"tools": [], "context": [], "forwardedProps": {}}
    response: Any = await send(server, user, "post", f"fork/{source}/", body)
    assert response.status_code == 200, response.content
    frames = "".join([chunk.decode() async for chunk in response.streaming_content])
    assert "RUN_FINISHED" in frames, frames


async def _save(server: Any, user: Any, thread: str) -> int:
    body = asking(threadId=thread, mode="snapshot")
    return (await send(server, user, "post", "widgets/", body)).status_code


async def _saved_total() -> int:
    return _total({"content": {"a2ui_operations": (await Widget.objects.aget()).operations}})


def _surfaces(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in messages if message["role"] == "activity"]


def _total(surface: dict[str, Any]) -> int:
    return surface["content"]["a2ui_operations"][-1]["updateDataModel"]["value"]["total"]


def _as(user: Any) -> Any:
    return SimpleNamespace(user=user)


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


async def test_a_fork_shows_the_surface_drawn_before_it_and_saves_it() -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(), ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")

    messages = await _messages(server, ana, "t2")

    assert [message["id"] for message in _surfaces(messages)] == [_ID]
    (surface,) = _surfaces(messages)
    assert messages[messages.index(surface) - 1]["toolCallId"] == "draw-1"
    assert await _save(server, ana, "t2") == 201
    assert (await Widget.objects.aget()).operations == surface["content"]["a2ui_operations"]


async def test_a_fork_shows_a_surface_drawn_turns_before_the_run_it_forked() -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(), ana, run="r1")
    posted = _asked_after(await _messages(server, ana))
    await chat(server, ana, run="r2", messages=posted)
    await _fork(server, ana, "r2", run="r3", thread="t2")

    assert [m["id"] for m in _surfaces(await _messages(server, ana, "t2"))] == [_ID]
    assert await _save(server, ana, "t2") == 201


async def test_a_fork_of_a_fork_shows_the_surface_drawn_before_both() -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(), ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")
    await _fork(server, ana, "r2", run="r3", thread="t3")

    assert [m["id"] for m in _surfaces(await _messages(server, ana, "t3"))] == [_ID]
    assert await _save(server, ana, "t3") == 201


async def test_a_fork_of_a_fork_shows_the_surface_as_the_nearest_thread_drew_it() -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(model=_drawing(1, "draw-1")), ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")
    posted = _asked_after(await _messages(server, ana, "t2"))
    drawing = _server(model=_drawing(2, "draw-1"))
    await chat(drawing, ana, thread="t2", run="r3", messages=posted)
    await _fork(server, ana, "r3", run="r4", thread="t3")

    (surface,) = _surfaces(await _messages(server, ana, "t3"))

    assert _total(surface) == 2


async def test_a_fork_shows_the_surface_as_it_was_when_it_was_forked() -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(model=_drawing(1, "draw-1")), ana, run="r1")
    posted = _asked_after(await _messages(server, ana))
    await chat(_server(model=_drawing(2, "draw-1")), ana, run="r2", messages=posted)
    await _fork(server, ana, "r1", run="r3", thread="t2")

    (surface,) = _surfaces(await _messages(server, ana, "t2"))

    assert _total(surface) == 1
    assert await _save(server, ana, "t2") == 201
    assert await _saved_total() == 1


async def test_a_fork_that_drew_the_surface_again_shows_its_own() -> None:
    ana, counting = await person("ana"), _Counting()
    await chat(_server(model=_drawing(1, "draw-1")), ana, run="r1")
    server = _server(counting, model=chatting())
    await _fork(server, ana, "r1", run="r2", thread="t2")
    posted = _asked_after(await _messages(server, ana, "t2"))
    drawing = _server(model=_drawing(2, "draw-1"))
    await chat(drawing, ana, thread="t2", run="r3", messages=posted)
    counting.reads.clear()

    (surface,) = _surfaces(await _messages(server, ana, "t2"))

    assert _total(surface) == 2
    assert counting.reads == {"list_runs": 1, "list_events": 1, "latest_snapshot": 1}


async def test_a_surface_the_fork_edited_away_cannot_be_saved_there() -> None:
    ana, counting = await person("ana"), _Counting()
    server = _server(counting, model=chatting())
    await chat(_server(), ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2", asks="u-r1")

    assert _surfaces(await _messages(server, ana, "t2")) == []
    counting.reads.clear()
    assert await _save(server, ana, "t2") == 404
    assert counting.reads["get_run"] == 0
    assert await _save(server, ana, "t1") == 201


async def test_a_fork_whose_snapshot_was_compacted_still_shows_the_surface() -> None:
    ana = await person("ana")
    compacts = [CompactionThreshold(tokens=1), SlidingWindowCompaction(keep_messages=1)]
    await chat(_server(), ana, run="r1")
    server = _server(model=chatting(("list_orders", {}, "call-2")), capabilities=compacts)
    await _fork(server, ana, "r1", run="r2", thread="t2")
    snapshot = await DefaultStepStore(_as(ana)).latest_snapshot(run_id="r2")
    held = [getattr(part, "tool_call_id", None) for m in snapshot.messages for part in m.parts]
    assert "draw-1" not in held

    assert [m["id"] for m in _surfaces(await _messages(server, ana, "t2"))] == [_ID]


async def test_a_fork_whose_history_was_trimmed_without_a_compaction_shows_nothing() -> None:
    ana = await person("ana")
    await chat(_server(), ana, run="r1")
    trims = [ProcessHistory(lambda messages: messages[-1:])]
    server = _server(model=chatting(), capabilities=trims)
    await _fork(server, ana, "r1", run="r2", thread="t2")

    messages = await _messages(server, ana, "t2")

    assert "draw-1" in [m.get("toolCallId") for m in messages]
    assert _surfaces(messages) == []


async def test_a_fork_in_a_scoped_store_shows_the_surface() -> None:
    ana, steps = await person("ana"), ScopedStepStore(DefaultStepStore, scope="internal")
    await chat(_server(steps), ana, run="r1")
    server = _server(steps, model=chatting())
    await _fork(server, ana, "r1", run="r2", thread="t2")

    assert [m["id"] for m in _surfaces(await _messages(server, ana, "t2"))] == [_ID]


async def test_a_fork_never_reads_another_persons_run_of_the_same_id() -> None:
    ana, bob, server = await person("ana"), await person("bob"), _server(model=chatting())
    await chat(_server(model=_drawing(1, "draw-1")), ana, run="r1")
    await chat(_server(model=_drawing(2, "draw-1")), bob, run="r1")
    await _fork(server, bob, "r1", run="r2", thread="t2")

    (surface,) = _surfaces(await _messages(server, bob, "t2"))
    assert _total(surface) == 2
    assert await _save(server, bob, "t2") == 201
    assert await _saved_total() == 2

    await StoredRun.objects.filter(owner_id=str(bob.pk), run_id="r1").adelete()
    assert _surfaces(await _messages(server, bob, "t2")) == []


async def test_a_fork_whose_source_run_is_gone_shows_nothing() -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(), ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")
    await StoredRun.objects.filter(run_id="r1").adelete()

    assert _surfaces(await _messages(server, ana, "t2")) == []
    assert await _save(server, ana, "t2") == 404


@pytest.mark.parametrize("goes_on", [False, True])
async def test_a_fork_whose_own_first_run_is_gone_has_lost_its_source(goes_on: bool) -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(), ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")
    if goes_on:
        messages = [m for m in await _messages(server, ana, "t2") if m["role"] != "activity"]
        await chat(server, ana, run="r3", thread="t2", messages=_asked_after(messages))
        assert len(_surfaces(await _messages(server, ana, "t2"))) == 1
    await StoredRun.objects.filter(run_id="r2").adelete()

    assert _surfaces(await _messages(server, ana, "t2")) == []
    assert await _save(server, ana, "t2") == 404


async def test_a_fork_of_a_fork_stops_at_a_thread_whose_first_run_is_gone() -> None:
    ana, server = await person("ana"), _server(model=chatting())
    await chat(_server(), ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")
    posted = _asked_after(await _messages(server, ana, "t2"))
    await chat(server, ana, run="r3", thread="t2", messages=posted)
    await _fork(server, ana, "r3", run="r4", thread="t3")
    assert len(_surfaces(await _messages(server, ana, "t3"))) == 1
    await StoredRun.objects.filter(run_id="r2").adelete()

    assert await _save(server, ana, "t3") == 404


async def test_runs_that_name_each_other_as_parents_are_read_once() -> None:
    ana, counting = await person("ana"), _Counting()
    server = _server(counting, model=chatting(("list_orders", {}, "call-1")))
    await chat(server, ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")
    await StoredRun.objects.filter(run_id="r1").aupdate(parent_run_id="r2")
    counting.reads.clear()

    messages = await asyncio.wait_for(_messages(server, ana, "t2"), 10)

    assert _surfaces(messages) == []
    assert counting.reads == {
        "list_runs": 2,
        "list_events": 2,
        "latest_snapshot": 2,
        "get_run": 1,
    }


async def test_a_run_met_again_among_a_source_threads_runs_is_not_read_again() -> None:
    ana, counting = await person("ana"), _Counting()
    server = _server(counting, model=chatting(("list_orders", {}, "call-1")))
    await chat(server, ana, run="r1")
    await _fork(server, ana, "r1", run="r2", thread="t2")
    await chat(server, ana, run="r3")
    await StoredRun.objects.filter(run_id="r1").aupdate(parent_run_id="r3")
    counting.reads.clear()

    messages = await asyncio.wait_for(_messages(server, ana, "t2"), 10)

    assert _surfaces(messages) == []
    assert counting.reads["list_events"] == counting.reads["latest_snapshot"] == 3


async def test_a_source_run_of_no_thread_is_read_alone() -> None:
    ana, counting = await person("ana"), _Counting()
    await chat(_server(model=_drawing(1, "draw-1")), ana, thread="t0", run="r0")
    await chat(_server(model=chatting(("list_orders", {}, "draw-1"))), ana, run="r1")
    server = _server(counting, model=chatting())
    await _fork(server, ana, "r1", run="r2", thread="t2")
    await StoredRun.objects.filter(run_id="r1").aupdate(conversation_id=None)
    counting.reads.clear()

    assert _surfaces(await _messages(server, ana, "t2")) == []
    assert counting.reads["list_runs"] == 1


async def test_a_call_that_drew_nothing_ends_at_the_first_thread() -> None:
    ana, counting = await person("ana"), _Counting()
    await chat(_server(), ana, run="r1")
    server = _server(counting, model=chatting())
    await _fork(server, ana, "r1", run="r2", thread="t2")
    counting.reads.clear()

    messages = await _messages(server, ana, "t2")

    assert [m["toolCallId"] for m in messages if m["role"] == "tool"] == ["call-1", "draw-1"]
    assert counting.reads == {
        "list_runs": 2,
        "list_events": 2,
        "latest_snapshot": 2,
        "get_run": 1,
    }


async def test_a_thread_that_is_no_fork_costs_no_more_reads() -> None:
    ana, counting = await person("ana"), _Counting()
    await chat(_server(model=chatting()), ana, run="r1")
    server = _server(counting, model=chatting(("list_orders", {}, "call-1")))
    await chat(server, ana, run="r2")
    counting.reads.clear()

    assert _surfaces(await _messages(server, ana)) == []
    assert counting.reads == {"list_runs": 1, "list_events": 2, "latest_snapshot": 1}


async def test_the_reads_of_a_fork_do_not_grow_with_the_tool_messages() -> None:
    reads = {}
    for name, calls in {"one": ["d1"], "four": ["d1", "d2", "d3", "d4"]}.items():
        user, counting = await person(name), _Counting()
        await chat(_server(model=_drawing(1, *calls)), user, run=f"r-{name}")
        server = _server(counting, model=chatting())
        await _fork(server, user, f"r-{name}", run=f"f-{name}", thread="t2")
        counting.reads.clear()
        found = _surfaces(await _messages(server, user, "t2"))
        assert [m["id"] for m in found] == [f"a2ui-surface-{call}" for call in calls]
        reads[name] = dict(counting.reads)

    assert reads["one"] == reads["four"]
    assert reads["one"] == {
        "list_runs": 2,
        "list_events": 2,
        "latest_snapshot": 2,
        "get_run": 1,
    }
