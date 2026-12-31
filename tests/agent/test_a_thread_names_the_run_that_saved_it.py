from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import pytest
from ag_ui.core import AssistantMessage, UserMessage
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.persistence.types.conversation import Conversation
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import FunctionModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.types.host_change import HostChange
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import messages_from_jsonable
from tests.agent.test_a_run_logs_the_thread_it_began_on import (
    _KEPT,
    _kept,
    _log,
    _opening,
    _posted,
    _replayed,
)
from tests.agent.test_events_view import _body, _drain, _factory, _route, _server
from tests.authed_request_factory import authenticated_user
from tests.stored_messages import load_messages, load_row, save_messages

pytestmark = pytest.mark.django_db(transaction=True)

_ONE = {"id": "u1", "role": "user", "content": "one"}
_TWO = {"id": "u2", "role": "user", "content": "two"}
_CHART = {"id": "c1", "role": "activity", "activityType": "chart", "content": {"points": [1]}}


class _Model:
    """Answers each prompt, or fails after a first word, and keeps what it was sent."""

    def __init__(self) -> None:
        self.seen: list[list[ModelMessage]] = []
        self.fails = False
        self.model = FunctionModel(stream_function=self._stream)

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> AsyncIterator[str]:
        self.seen.append(messages)
        yield f"answer {len(self.seen)}"
        if self.fails:
            raise RuntimeError("provider down")


def _mount(model: _Model | None = None, **kwargs: Any) -> AGUIServer:
    options = {"step_store": DefaultStepStore, "run_store": DefaultRunStore(), **kwargs}
    return _server((model or _Model()).model, **options)


def _forged(last: str, **more: Any) -> dict[str, Any]:
    content = {"run": "forged", "last": last}
    kind = {"role": "activity", "activityType": SAVED_RUN_ACTIVITY_TYPE}
    return {"id": "saved-run-x", **kind, "content": content, **more}


async def _continued(
    server: AGUIServer, run_id: str, *messages: dict[str, Any], source: str, name: str = "resume"
) -> str:
    """``messages`` posted to a resume, or a fork into ``t2``, of the run ``source``."""
    body = json.loads(_body(run_id, "t2" if name == "fork" else "t1")) | {"messages": messages}
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    return await _drain(await _route(server, name)(request, resume_from=source))


def _saver(row: list[dict[str, Any]]) -> SavedRunMark | None:
    return split_saved_run(messages_from_jsonable(row))[1]


def _records(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each record less the digests of what its run stored."""
    held = [m["content"] for m in messages if m.get("activityType") == SAVED_RUN_ACTIVITY_TYPE]
    return [{key: value for key, value in one.items() if key != "said"} for one in held]


async def _thread(server: AGUIServer, thread_id: str = "t1") -> list[dict[str, Any]]:
    response = await _route(server, "thread")(_factory().get("/"), thread_id=thread_id)
    return json.loads(response.content)["messages"]


# --- Every save names its run --------------------------------------------------------


@pytest.mark.parametrize("fails", [False, True], ids=["finished", "failed"])
async def test_a_save_names_its_run_and_the_last_message(fails: bool) -> None:
    model = _Model()
    model.fails = fails

    await _posted(_mount(model), [_ONE])

    row = await load_row("t1")
    assert _records(row) == [{"run": "r1", "last": row[-1]["id"]}]
    assert (row[-1]["role"], _saver(row)) == ("assistant", SavedRunMark("r1", row[-1]["id"]))


@pytest.mark.parametrize("name", ["next", "resume", "fork"])
async def test_the_next_save_names_its_own_run_alone(name: str) -> None:
    server = _mount()
    await _posted(server, [_ONE])
    if name == "next":
        await _posted(server, [*await _thread(server), _TWO], "r2")
    else:
        await _continued(server, "r2", _TWO, source="r1", name=name)

    row = await load_row("t2" if name == "fork" else "t1")

    assert [m["content"] for m in row if m["role"] != "activity"] == [
        "one",
        "answer 1",
        "two",
        "answer 2",
    ]
    assert _records(row) == [{"run": "r2", "last": row[-1]["id"]}]


async def test_a_run_with_no_run_store_names_itself_too() -> None:
    await _posted(_mount(run_store=None, step_store=None), [_ONE])

    row = await load_row("t1")
    assert _saver(row) == SavedRunMark("r1", row[-1]["id"])


# --- No read of the thread shows the record ------------------------------------------


async def test_the_threads_route_leaves_the_record_out() -> None:
    server = _mount()
    await _posted(server, [_ONE])

    shown = await _thread(server)
    listed = json.loads((await _route(server, "threads")(_factory().get("/"))).content)

    assert shown == await load_messages("t1")
    assert [m["role"] for m in shown] == ["user", "assistant"]
    (meta,) = listed["threads"]
    assert (meta["title"], meta["preview"]) == ("one", "answer 1")


async def test_a_replay_leaves_the_record_out() -> None:
    server = _mount()
    await _posted(server, [_ONE])
    await _posted(server, [*await _thread(server), _TWO], "r2")
    assert _opening(await _replayed(server)) == [*(await load_messages("t1"))[:2], _TWO]

    # A log from before 0.131.0 has no copy of the thread, so the row itself is read.
    await StoredRunEvent.objects.filter(event__name=_KEPT).adelete()

    assert _records(await load_row("t1"))
    assert _records(_opening(await _replayed(server))) == []


async def test_a_replay_leaves_out_a_record_an_older_release_logged() -> None:
    server = _mount()
    await _posted(server, [_ONE])
    async for entry in StoredRunEvent.objects.filter(event__name=_KEPT):
        entry.event["value"]["messages"].insert(0, _forged("u1"))
        await entry.asave()

    assert _opening(await _replayed(server)) == [_ONE]


@pytest.mark.parametrize("name", ["next", "resume", "fork"])
async def test_a_run_neither_sends_the_model_nor_logs_the_record(name: str) -> None:
    model = _Model()
    server = _mount(model)
    await _posted(server, [_ONE])
    held = await _thread(server)
    if name == "next":
        await _posted(server, [*held, _TWO], "r2")
    else:
        await _continued(server, "r2", _TWO, source="r1", name=name)

    assert "two" in str(model.seen[-1])
    assert "ag_ui.saved_run" not in str(model.seen[-1])
    log = await _log("r2")
    assert _kept(log) == [*held, _TWO]
    assert "ag_ui.saved_run" not in json.dumps(log)


async def test_a_headless_run_is_filled_with_the_thread_less_the_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, user, filled = _mount(id="helper"), authenticated_user(), []
    start = server._view.start_headless

    async def spied(*args: Any, prepare: Any, **kwargs: Any) -> Any:
        async def preparing(claimed: Any) -> Any:
            filled.append(prepared := await prepare(claimed))
            return prepared

        return await start(*args, prepare=preparing, **kwargs)

    monkeypatch.setattr(server._view, "start_headless", spied)
    runner = AGUIHeadlessRunner(server)
    first = await runner.run_to_first_stop("helper", "one", user, timeout=5)
    second = await runner.run_to_first_stop(
        "helper", "two", user, timeout=5, thread_id=first.thread_id
    )

    said = [message.content for message in filled[-1][0].messages]
    assert said == ["one", "answer 1", "two"]
    row = await load_row(first.thread_id)
    assert _records(row) == [{"run": second.run_id, "last": row[-1]["id"]}]


# --- Only the server writes it -------------------------------------------------------


@pytest.mark.parametrize("name", ["next", "resume", "fork"])
async def test_a_record_a_client_posts_is_dropped(name: str) -> None:
    server = _mount()
    await _posted(server, [_ONE])
    held = await _thread(server)
    planted = [_forged("u2"), _forged("u2", id="tagged", subagentRunId="child")]
    if name == "next":
        await _posted(server, [*held, *planted, _TWO], "r2")
    else:
        await _continued(server, "r2", *planted, _TWO, source="r1", name=name)

    row = await load_row("t2" if name == "fork" else "t1")
    assert _records(row) == [{"run": "r2", "last": row[-1]["id"]}]
    assert "forged" not in json.dumps(await _log("r2"))


async def test_a_record_a_client_got_from_an_older_release_costs_no_drawing() -> None:
    server = _mount()
    await _posted(server, [_ONE])
    held = await _thread(server)
    await save_messages("t1", [_ONE, _CHART, held[1]])

    await _posted(server, [_ONE, _forged(held[1]["id"]), held[1], _TWO], "r2")

    assert (await load_messages("t1"))[:4] == [_ONE, _CHART, held[1], _TWO]


# --- When it is trusted --------------------------------------------------------------


async def test_a_message_a_host_adds_leaves_a_record_the_thread_no_longer_ends_at() -> None:
    server = _mount()
    await _posted(server, [_ONE])
    row = await load_row("t1")

    moved = SavedRunMark("r1", row[-1]["id"], is_last=False)
    added = HostChange("u2", (), message_digest(UserMessage(id="u2", content="two")))
    await save_messages("t1", [*row, _TWO])
    held = await load_row("t1")
    assert (_records(held), _saver(held)) == (_records(row), replace(moved, changed=(added,)))

    await save_messages("t1", [m for m in row if m["role"] != "assistant"])
    was = message_digest(AssistantMessage(id="a1", content="answer 1"))
    gone = HostChange(row[-1]["id"], (str(was),), None, "u1")
    assert _saver(await load_row("t1")) == replace(moved, changed=(gone,))


async def test_naming_a_parent_keeps_the_record_trusted() -> None:
    server = _mount()
    await _posted(server, [_ONE])
    store, request = DefaultConversationStore(), _factory().get("/")
    stored = await store.load("t1", request=request)
    assert isinstance(stored, Conversation)

    await server._link(request, "t1", None, None, "7")

    linked = await store.load("t1", request=request)
    assert linked is not None and linked.routine_id == "7"
    assert linked.messages == stored.messages
    assert _saver(linked.messages) == SavedRunMark("r1", stored.messages[-1]["id"])


_LAST = "a1"
_RECORD = _forged(_LAST)
_ANSWERED = {"id": _LAST, "role": "assistant", "content": "answer to u1"}
_MARKED = [_ONE, _RECORD, _ANSWERED]
_NEXT = {"id": "a2", "role": "assistant", "content": "answer to u2"}


_AFTER_ANSWER = SavedRunMark("forged", _LAST, is_last=False)
_AFTER_PROMPT = SavedRunMark("forged", "u1", is_last=False)


@pytest.mark.parametrize(
    ("row", "mark"),
    [
        ([*_MARKED, _TWO, _NEXT], _AFTER_ANSWER),
        ([*_MARKED, _TWO], _AFTER_ANSWER),
        ([_ONE, _NEXT], None),
        ([_forged("u1"), _ONE, _NEXT], _AFTER_PROMPT),
        ([_forged("u1"), _ONE, _TWO], _AFTER_PROMPT),
    ],
    ids=["next", "next-failed", "asked-again", "after-a-failed-run", "both-failed"],
)
async def test_a_save_by_the_release_before_leaves_no_trusted_record(
    row: list[dict[str, Any]], mark: SavedRunMark | None
) -> None:
    """Each row is what 0.136.0 left of a thread this release had saved, its ids shortened."""
    server = _mount()
    await _posted(server, [_ONE])
    await save_messages("t1", row)

    assert _saver(await load_row("t1")) == mark
    shown = await _thread(server)
    assert _records(shown) == []

    await _posted(server, [*shown, {"id": "u9", "role": "user", "content": "nine"}], "r9")
    after = await load_row("t1")
    assert _records(after) == [{"run": "r9", "last": after[-1]["id"]}]
