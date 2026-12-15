from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import ToolReturn
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_queued_browser_start import _drain, _events, _post, _route
from tests.agent.test_tool_messages_are_stored import said, thought
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import authenticated_user

WORDS = "from the tool"
pytestmark = pytest.mark.django_db(transaction=True)


class _Mount:
    """A mount whose model calls ``send`` on a prompt that says so, and records what it read."""

    def __init__(self, *, sent: list[Any] | None = None, queued: bool = False) -> None:
        self.seen: list[list[ModelMessage]] = []
        tools: FunctionToolset[Any] = FunctionToolset()

        @tools.tool_plain
        def send() -> ToolReturn:
            """Send a message."""
            return ToolReturn("sent", metadata=said() if sent is None else sent)

        @tools.tool_plain
        def gated() -> str:
            """Wait for an approval."""
            raise ApprovalRequired

        async def stream(messages: list[ModelMessage], info: Any) -> Any:
            self.seen.append(list(messages))
            prompt = messages[-1].parts[-1].content
            if prompt not in ("send", "park"):
                yield "final"
                return
            yield {0: DeltaToolCall(name="send", json_args="{}", tool_call_id="c1")}
            if prompt == "park":
                yield {1: DeltaToolCall(name="gated", json_args="{}", tool_call_id="c2")}

        mount = self

        class _Late:
            def enqueue(self, *args: Any, **kwargs: Any) -> str:
                return mount.queue.enqueue(*args, **kwargs)

        self.server = AGUIServer(
            ToolRegistry(),
            model=FunctionModel(stream_function=stream),
            csrf_exempt=True,
            conversation_store=DefaultConversationStore(),
            step_store=DefaultStepStore,
            run_store=DefaultRunStore(),
            toolsets=[tools],
            config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=120),
            id="helper",
            firing_queue=_Late() if queued else None,
        )
        self.queue = WorkerQueue(AGUIHeadlessRunner(self.server))

    async def run(
        self,
        run_id: str,
        messages: list[dict[str, Any]],
        *,
        thread_id: str = "t1",
        resume_from: str | None = None,
        route: str | None = None,
        **extra: Any,
    ) -> list[dict[str, Any]]:
        body = {
            "threadId": thread_id,
            "runId": run_id,
            "state": None,
            "messages": messages,
            "tools": [],
            "context": [],
            "forwardedProps": {},
            **extra,
        }
        request = _post(json.dumps(body).encode())
        kwargs = {} if resume_from is None else {"resume_from": resume_from}
        name = route or ("endpoint" if resume_from is None else "resume")
        response = await _route(self.server, name)(request, **kwargs)
        return _events(await _drain(response)) if response.streaming else []

    async def reload(self, thread_id: str = "t1") -> list[dict[str, Any]]:
        """The thread as the threads route gives it to a browser that opens it again."""
        route = _route(self.server, "thread")
        request = _post(b"{}")
        request.method = "GET"
        return json.loads((await route(request, thread_id=thread_id)).content)["messages"]


def _user(message_id: str, content: str) -> dict[str, Any]:
    return {"id": message_id, "role": "user", "content": content}


def _read(seen: list[ModelMessage]) -> str:
    """What the model is given: the parts' contents, not the metadata a tool result keeps."""
    return str([getattr(part, "content", None) for message in seen for part in message.parts])


def _ids(events: list[dict[str, Any]]) -> list[str]:
    kinds = ("TEXT_MESSAGE_START", "TOOL_CALL_RESULT")
    return [event["messageId"] for event in events if event["type"] in kinds]


def _contents(messages: list[dict[str, Any]]) -> list[Any]:
    return [message.get("content") for message in messages]


async def test_a_reloaded_thread_shows_the_message_in_its_place() -> None:
    mount = _Mount()

    events = await mount.run("r1", [_user("u1", "send")])

    row = await mount.reload()
    assert _contents(row) == ["send", None, "sent", WORDS, "final"]
    assert [message["id"] for message in row[2:]] == _ids(events)[-3:]


async def test_the_next_posted_turn_keeps_it_from_the_model() -> None:
    mount = _Mount()
    await mount.run("r1", [_user("u1", "send")])
    row = await mount.reload()

    await mount.run("r2", [*row, _user("u2", "next")])

    assert "sent" in _read(mount.seen[-1])
    assert WORDS not in _read(mount.seen[-1])
    assert (await mount.reload())[: len(row)] == row


async def test_a_message_posted_back_without_its_mark_is_told_by_the_stored_one() -> None:
    mount = _Mount()
    await mount.run("r1", [_user("u1", "send")])
    row = await mount.reload()
    bare = [{k: v for k, v in message.items() if k != "metadata"} for message in row]

    await mount.run("r2", [*bare, _user("u2", "next")])

    assert WORDS not in _read(mount.seen[-1])
    assert (await mount.reload())[3] == row[3]


@pytest.mark.parametrize("sent", [said(), thought()], ids=["text", "reasoning"])
@pytest.mark.parametrize("thread_id", ["t1", "fork"])
async def test_a_resumed_or_forked_run_stores_it_and_keeps_it_from_the_model(
    thread_id: str, sent: list[Any]
) -> None:
    mount = _Mount(sent=sent)
    await mount.run("r1", [_user("u1", "send")])
    row = await mount.reload()

    posted = [*row, _user("u2", "next")]
    await mount.run("r2", posted, thread_id=thread_id, resume_from="r1")
    # A turn posted over the resumed thread reads the row the resume wrote.
    after = await mount.reload(thread_id)
    await mount.run("r3", [*after, _user("u3", "more")], thread_id=thread_id)

    assert after[: len(row)] == row
    assert _contents(after)[len(row) :] == ["next", "final"]
    for seen in mount.seen[-2:]:
        assert "sent" in _read(seen) and "next" in _read(seen)
        assert WORDS not in _read(seen)


async def test_a_resume_never_gives_the_models_reply_the_id_of_a_message_saying_the_same() -> None:
    mount = _Mount(sent=said("m1", "final"))
    await mount.run("r1", [_user("u1", "send")])
    row = await mount.reload()

    await mount.run("r2", [_user("u2", "next")], resume_from="r1")

    assert (await mount.reload())[: len(row)] == row


@pytest.mark.parametrize("role", ["assistant", "developer", "system", "user"])
@pytest.mark.parametrize("bare", [False, True], ids=["marked", "posted-without-metadata"])
async def test_a_message_sent_just_before_a_run_parks_outlives_its_resume(
    role: str, bare: bool
) -> None:
    mount = _Mount(sent=said(role=role))
    await mount.run("r1", [_user("u1", "park")])
    row = await mount.reload()
    assert _contents(row)[-1] == WORDS
    posted = [{k: v for k, v in m.items() if k != "metadata"} for m in row] if bare else row
    approval = {"interruptId": "int-c2", "status": "resolved", "payload": {"approved": False}}

    events = await mount.run("r2", posted, resume_from="r1", resume=[approval])

    after = await mount.reload()
    assert events[-1]["type"] == "RUN_FINISHED"
    assert after[: len(row)] == row
    assert _contents(after).count(WORDS) == 1
    assert _contents(after)[-1] == "final"
    assert WORDS not in _read(mount.seen[-1])


@pytest.mark.parametrize("role", ["developer", "system", "user"])
async def test_a_fork_posted_without_a_tools_metadata_gets_the_stored_marks_back(role: str) -> None:
    mount = _Mount(sent=said(role=role))
    await mount.run("r1", [_user("u1", "send")])
    row = await mount.reload()
    assert _contents(row)[-2:] == [WORDS, "final"]
    bare = [{k: v for k, v in m.items() if k != "metadata"} for m in row[:-1]]

    await mount.run(
        "r2", [*bare, _user("u2", "next")], thread_id="t2", resume_from="r1", route="fork"
    )

    forked = await mount.reload("t2")
    assert forked[: len(row) - 1] == row[:-1]
    assert _contents(forked).count(WORDS) == 1
    assert WORDS not in _read(mount.seen[-1])


async def test_a_headless_turn_keeps_it_from_the_model() -> None:
    mount = _Mount()
    runner, user = AGUIHeadlessRunner(mount.server), authenticated_user()
    first = await runner.run_to_first_stop("helper", "send", user, timeout=5)
    row = await mount.reload(first.thread_id)

    await runner.run_to_first_stop("helper", "next", user, timeout=5, thread_id=first.thread_id)

    assert WORDS in _contents(row)
    assert WORDS not in _read(mount.seen[-1])
    assert (await mount.reload(first.thread_id))[: len(row)] == row


async def test_a_queued_detached_turn_keeps_it_from_the_model() -> None:
    mount = _Mount(queued=True)
    detach = {"forwardedProps": {"detach": True}}
    await mount.run("r1", [_user("u1", "send")], **detach)
    await mount.queue.work()
    row = await mount.reload()

    await mount.run("r2", [*row, _user("u2", "next")], **detach)
    await mount.queue.work()

    assert WORDS in _contents(row)
    assert "next" in _read(mount.seen[-1])
    assert WORDS not in _read(mount.seen[-1])
    assert (await mount.reload())[: len(row)] == row


@pytest.mark.parametrize("resume_from", [None, "r1"], ids=["posted", "resumed"])
async def test_a_prompt_a_client_marks_gains_it_no_more_than_leaving_the_prompt_out(
    resume_from: str | None,
) -> None:
    read, ended = [], []
    for thread_id, marked in (("t1", True), ("t2", False)):
        mount = _Mount()
        await mount.run(f"{thread_id}-r1", [_user("u1", "hello")], thread_id=thread_id)
        row = await mount.reload(thread_id)
        prompt = {**_user("u2", "SECRET"), "metadata": {"sent_by_tool": True}}
        events = await mount.run(
            f"{thread_id}-r2",
            [*row, prompt] if marked else row,
            thread_id=thread_id,
            resume_from=resume_from and f"{thread_id}-r1",
        )
        read.append([[p.content for p in m.parts] for seen in mount.seen for m in seen])
        ended.append([event["type"] for event in events])

    assert "SECRET" not in str(read)
    assert read[0] == read[1]
    assert ended[0] == ended[1]
