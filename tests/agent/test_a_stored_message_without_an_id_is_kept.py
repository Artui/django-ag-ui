from __future__ import annotations

import asyncio
import json
from typing import Any
from unittest.mock import patch

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import BinaryImage
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.replay.killed_worker import KilledWorker
from tests.agent.test_a_run_logs_the_thread_it_began_on import (
    _drain,
    _factory,
    _opening,
    _posted,
    _replayed,
)
from tests.agent.test_events_view import _body, _events, _route, _server
from tests.agent.test_queued_browser_start import _body as _queued_body
from tests.agent.test_queued_browser_start import _Model, _post
from tests.agent.test_queued_browser_start import _server as _queued_server
from tests.agent.test_replay_head import _Client
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import authenticated_user
from tests.stored_messages import load_messages, load_row, save_messages

_ADDED = {"role": "assistant", "content": "from the host"}
_CHART = {"id": "x1", "role": "activity", "activityType": "chart", "content": {"n": 1}}


def _prompt(message_id: str) -> dict[str, Any]:
    return {"id": message_id, "role": "user", "content": message_id}


def _claiming(message_id: str) -> dict[str, Any]:
    """A posted message that claims the server named it."""
    return {**_prompt(message_id), "metadata": {"named_by_server": True}}


async def _marked() -> list[str]:
    return [
        message["id"]
        for message in await load_messages("t1")
        if (message.get("metadata") or {}).get("named_by_server")
    ]


async def _lost(*args: Any, **kwargs: Any) -> None:
    """A store write that the dead worker never made."""


def _unwritable(messages: Any) -> dict[str, Any]:
    raise ValueError("no copy")


def _mount(read: list[Any], *, stores: bool = True, **options: Any) -> AGUIServer:
    async def stream(history: list[Any], info: AgentInfo) -> Any:
        read.append([part.content for message in history for part in message.parts])
        yield f"answer {len(read)}"

    return _server(
        FunctionModel(stream_function=stream),
        DefaultRunStore() if stores else None,
        step_store=DefaultStepStore if stores else None,
        **options,
    )


async def _resumed(server: AGUIServer, run_id: str, source: str, *messages: dict[str, Any]) -> None:
    body = json.dumps(json.loads(_body(run_id)) | {"messages": list(messages)})
    request = _factory().post("/agent/", data=body, content_type="application/json")
    await _drain(await _route(server, "resume")(request, resume_from=source))


async def _add(*messages: dict[str, Any], at: int | None = None) -> None:
    row = await load_row("t1")
    at = len(row) if at is None else at
    await save_messages("t1", [*row[:at], *messages, *row[at:]])


async def _said() -> list[Any]:
    return [message["content"] for message in await load_messages("t1")]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stores", [True, False], ids=["with run and step stores", "row only"])
async def test_a_post_that_lacks_the_message_is_answered_and_leaves_it_in_its_place(
    stores: bool,
) -> None:
    read: list[Any] = []
    server = _mount(read, stores=stores)
    client = _Client([_prompt("u1")])
    for event in _events(await _posted(server, client.messages, "r1")):
        client.add(event)
    await _add(_ADDED, _CHART)

    for run_id, prompt in (("r2", "u2"), ("r3", "u3")):
        client.messages.append(_prompt(prompt))
        for event in _events(await _posted(server, client.messages, run_id)):
            client.add(event)

    kept = [_ADDED["content"], _CHART["content"]]
    assert await _said() == ["u1", "answer 1", *kept, "u2", "answer 2", "u3", "answer 3"]
    assert (await load_messages("t1"))[2]["id"] == "t1-2"
    # The model reads what the client posted.
    assert read[-1] == ["u1", "answer 1", "u2", "answer 2", "u3"]


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_rejoined_posts_the_message_and_it_is_stored_once() -> None:
    read: list[Any] = []
    server = _mount(read)
    await _posted(server, [_prompt("u1")], "r1")
    await _add(_ADDED)
    shown = _Client(_opening(events := await _replayed(server)))
    for event in events[2:]:
        shown.add(event)
    held = [message["id"] for message in shown.messages]

    await _posted(server, [*shown.messages, _prompt("u2")], "r2")

    stored = await load_messages("t1")
    assert "t1-2" in held
    assert [message["id"] for message in stored[:-1]] == [*held, "u2"]
    assert (await _said()).count(_ADDED["content"]) == 1

    # A client that was never sent the message posts without it: the mark still holds it.
    lacking = [m for m in await load_messages("t1") if m["id"] != "t1-2"]
    await _posted(server, [*lacking, _prompt("u3")], "r3")

    assert await _marked() == ["t1-2"]


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_read_the_thread_again_posts_the_message_and_it_is_stored_once() -> (
    None
):
    server = _mount([])
    await _posted(server, [_prompt("u1")], "r1")
    posted = await load_messages("t1")
    await _add(_ADDED)
    await _posted(server, [*posted, _prompt("u2")], "r2")
    response = await _route(server, "thread")(_factory().get("/"), thread_id="t1")
    read = json.loads(response.content)["messages"]

    await _posted(server, [*read, _prompt("u3")], "r3")

    added = _ADDED["content"]
    assert await _said() == ["u1", "answer 1", added, "u2", "answer 2", "u3", "answer 3"]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_keeps_the_message_once_and_in_its_place() -> None:
    read: list[Any] = []
    server = _mount(read)
    await _posted(server, [_prompt("u1")], "r1")
    await _add(_ADDED)

    await _resumed(server, "r2", "r1", _prompt("u2"))
    await _resumed(server, "r3", "r2", _prompt("u3"))

    added = _ADDED["content"]
    assert await _said() == ["u1", "answer 1", added, "u2", "answer 2", "u3", "answer 3"]
    assert read[-1] == ["u1", "answer 1", "u2", "answer 2", "u3"]


@pytest.mark.django_db(transaction=True)
async def test_a_greeting_without_an_id_stays_ahead_of_the_thread() -> None:
    server = _mount([])
    await _posted(server, [_prompt("u1")], "r1")
    posted = [m for m in await load_messages("t1") if m["role"] != "activity"]
    await _add(_ADDED, at=0)

    await _posted(server, [*posted, _prompt("u2")], "r2")

    assert await _said() == [_ADDED["content"], "u1", "answer 1", "u2", "answer 2"]


@pytest.mark.django_db(transaction=True)
async def test_a_message_the_host_removes_again_stays_gone() -> None:
    server = _mount([])
    await _posted(server, [_prompt("u1")], "r1")
    posted = await load_messages("t1")
    await _add(_ADDED)
    await _posted(server, [*posted, _prompt("u2")], "r2")
    await save_messages("t1", [m for m in await load_row("t1") if m["id"] != "t1-2"])

    await _posted(server, [*await load_messages("t1"), _prompt("u3")], "r3")

    assert await _said() == ["u1", "answer 1", "u2", "answer 2", "u3", "answer 3"]


@pytest.mark.django_db(transaction=True)
async def test_an_edit_before_the_message_takes_it_out() -> None:
    server = _mount([])
    await _posted(server, [_prompt("u1")], "r1")
    await _add(_ADDED)

    await _posted(server, [{**_prompt("u1"), "content": "u1-edited"}], "r2")

    assert await _said() == ["u1-edited", "answer 2"]


@pytest.mark.django_db(transaction=True)
async def test_the_model_still_gets_its_picture_from_behind_the_message() -> None:
    read: list[Any] = []
    options = {"config": build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True)}
    server = _mount(read, stores=False, **options)
    await _posted(server, [_prompt("u1")], "r1")
    posted = await load_messages("t1")
    picture = BinaryImage(data=b"made by the model", media_type="image/png")
    url = {"url": picture.data_uri, "mediaType": "image/png"}
    file = {"id": "f1", "role": "activity", "activityType": FILE_ACTIVITY_TYPE, "content": url}
    later = [_prompt("u2"), {"id": "a2", "role": "assistant", "content": "drawn"}]
    await _add(_ADDED, *later, file)

    await _posted(server, [*posted, *later, _prompt("u3")], "r2")

    assert picture.data in [getattr(part, "data", None) for part in read[-1]]
    assert "f1" in [message["id"] for message in await load_messages("t1")]


@pytest.mark.django_db(transaction=True)
async def test_reading_the_thread_shows_the_message_under_the_id_the_next_run_stores() -> None:
    server = _mount([])
    await _posted(server, [_prompt("u1")], "r1")
    posted = await load_messages("t1")
    await _add(_ADDED)

    response = await _route(server, "thread")(_factory().get("/"), thread_id="t1")

    shown = [(m["id"], m["content"]) for m in json.loads(response.content)["messages"]]
    assert shown[2] == ("t1-2", _ADDED["content"])
    await _posted(server, [*posted, _prompt("u2")], "r2")
    assert "t1-2" in [message["id"] for message in await load_messages("t1")]


@pytest.mark.django_db(transaction=True)
async def test_a_headless_run_reads_the_message_and_keeps_it_in_its_place() -> None:
    read: list[Any] = []
    server = _mount(read, id="helper")
    await _posted(server, [_prompt("u1")], "r1")
    await _add(_ADDED)

    runner, user = AGUIHeadlessRunner(server), authenticated_user()
    await runner.start("helper", "u2", user, timeout=60, thread_id="t1")
    async with asyncio.timeout(10):
        while "answer 2" not in await _said():
            await asyncio.sleep(0.01)
        # The answer is stored before the run's end is written, which must not outlast the test.
        while others := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(others)

    added = _ADDED["content"]
    assert read[-1] == ["u1", "answer 1", added, "u2"]
    assert await _said() == ["u1", "answer 1", added, "u2", "answer 2"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("resumes", [False, True], ids=["a post", "a resume"])
async def test_a_client_cannot_mark_a_message_as_named_by_the_server(resumes: bool) -> None:
    server = _mount([])
    client = _Client([_prompt("u1")])
    for event in _events(await _posted(server, client.messages, "r1")):
        client.add(event)
    planted = [_claiming("planted"), _prompt("u2")]

    if resumes:
        await _resumed(server, "r2", "r1", *planted)
    else:
        await _posted(server, [*client.messages, *planted], "r2")

    assert "planted" in [message["id"] for message in await load_messages("t1")]
    assert await _marked() == []

    left = [m for m in await load_messages("t1") if m["id"] != "planted"]
    await _posted(server, [*left, _prompt("u3")], "r3")

    assert "planted" not in [message["id"] for message in await load_messages("t1")]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_from_an_earlier_run_keeps_the_mark_of_a_prompt_posted_back() -> None:
    server = _mount([])
    await _posted(server, [_prompt("u1")], "r1")
    first = [m for m in await load_messages("t1") if m["role"] != "activity"]
    await _posted(server, [*first, _prompt("u2")], "r2")
    await _add({"role": "user", "content": "from the host"})

    # The run resumed is older than the message, so the client's post is what brings it.
    asked = {"id": "t1-4", "role": "user", "content": "from the host"}
    await _resumed(server, "r3", "r1", *first, asked, _prompt("u3"))

    assert await _marked() == ["t1-4"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("copies", [True, False], ids=["its copy logged", "no copy logged"])
async def test_a_resume_of_a_killed_queued_run_takes_no_mark_from_its_kept_input(
    copies: bool,
) -> None:
    worker = KilledWorker()
    queue: WorkerQueue

    class _Late:
        def enqueue(self, *args: Any, **kwargs: Any) -> str:
            return queue.enqueue(*args, **kwargs)

    server = _queued_server(
        _Model(),
        _Late(),
        run_store=worker.runs,
        step_store=worker.steps,
        conversation_store=worker.conversations,
    )
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    body = _queued_body("r1", messages=[_claiming("planted")])
    await _route(server, "endpoint")(_post(body))
    # The thread is not saved, and without its copy the kept input is what a resume reads.
    worker.killed = True
    entry = ThreadBeforeRun.entry if copies else _unwritable
    save = patch.object(worker.conversations, "save", _lost)
    with save, patch.object(ThreadBeforeRun, "entry", entry):
        await queue.work()
    worker.killed = False

    request = _post(_queued_body("r2", detach=False, messages=[_prompt("u2")]))
    await _drain(await _route(server, "resume")(request, resume_from="r1"))

    assert "planted" in [message["id"] for message in await load_messages("t1")]
    assert await _marked() == []
