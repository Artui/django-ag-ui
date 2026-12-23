from __future__ import annotations

import asyncio
import io
import json
from typing import Any

import pytest
from django.http import StreamingHttpResponse
from django_service_specs import (
    FilePresenter,
    FileResult,
    SelectorKind,
    SelectorSpec,
    Unrestricted,
)
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.attachment_ref import AttachmentRef
from django_spec_agents.persistence.types.opened_attachment import OpenedAttachment
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from pydantic_ai.messages import BinaryContent, ModelMessage, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai_harness.ask_user import AskUser

from django_ag_ui import AGUIServer, ToolRegistry, tool
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user
from tests.stored_messages import load_messages

pytestmark = pytest.mark.django_db(transaction=True)

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
_ATTACHED = f"[chart.png] is a image/png file ({len(_PNG)} bytes); its contents were attached"
_GONE = {
    "read_attachment": "[chart.png] is no longer attached. Call read_attachment again with the "
    "same id ('a1') before using its contents.",
    "draw_chart": "[chart.png] is no longer attached. Call draw_chart again with the same "
    "arguments before using its contents.",
}
_ARGS = {
    "read_attachment": {"attachment_id": "a1"},
    "delete_thing": {"target": "widget-1"},
    "ask_user": {"question": "Which colour?"},
    "ask_user_question": {
        "questions": [
            {
                "question": "Which colour?",
                "header": "colour",
                "options": [
                    {"label": "blue", "description": "cold"},
                    {"label": "red", "description": "warm"},
                ],
            }
        ]
    },
}
_ASK_USER = {
    "name": "ask_user",
    "description": "Ask the user a question.",
    "parameters": {"type": "object", "properties": {"question": {"type": "string"}}},
}
_APPROVED = [{"interruptId": "int-second", "status": "resolved", "payload": {"approved": True}}]
_NEXT = {"id": "u2", "role": "user", "content": "and now?"}

readers = pytest.mark.parametrize("reader", ["read_attachment", "draw_chart"])
histories = pytest.mark.parametrize("history", ["posted", "stored"])


class _ChartStore:
    """An attachment store in which every id opens as a small PNG."""

    async def open(self, attachment_id: str, *, request: Any) -> OpenedAttachment:
        ref = AttachmentRef(id=attachment_id, name="chart.png", mime="image/png", size=len(_PNG))
        return OpenedAttachment(ref=ref, content=io.BytesIO(_PNG))


def _chart(user: Any) -> FileResult:
    """Draw the chart."""
    return FileResult(_PNG, "chart.png")


def _returns(messages: list[ModelMessage]) -> dict[str, Any]:
    """What each call came back with, by the call's id."""
    parts = [part for message in messages for part in message.parts]
    return {p.tool_call_id: p.content for p in parts if isinstance(p, ToolReturnPart)}


def _read(messages: list[ModelMessage]) -> tuple[int, str]:
    """How many files ``messages`` hold, and what they say the reader returned."""
    prompts = [p for m in messages for p in m.parts if isinstance(p, UserPromptPart)]
    items = [item for p in prompts if not isinstance(p.content, str) for item in p.content]
    return sum(isinstance(item, BinaryContent) for item in items), _returns(messages)["first"]


class _Mount:
    """A chat whose model calls ``reader``, then ``second`` if it is given, then answers."""

    def __init__(self, reader: str, second: str | None = None, **options: Any) -> None:
        self.calls = {"first": reader} | ({"second": second} if second else {})
        self.seen: list[list[ModelMessage]] = []
        registry = ToolRegistry()

        @tool(registry, destructive=True)
        def delete_thing(target: str) -> str:
            """Delete a thing."""
            return f"deleted {target}"

        spec = SelectorSpec(
            kind=SelectorKind.RETRIEVE,
            selector=_chart,
            presenter=FilePresenter("image/png"),
            permissions=[Unrestricted()],
        )
        defaults: dict[str, Any] = {
            "id": "helper",
            "model": self.model(),
            "csrf_exempt": True,
            "attachment_store": _ChartStore(),
            "service_specs": {"draw_chart": spec},
            "conversation_store": DefaultConversationStore(),
            "run_store": DefaultRunStore(),
            "step_store": DefaultStepStore,
            "config": build_ag_ui_config(
                heartbeat_seconds=0, tool_guard=ToolGuardConfig(enabled=True)
            ),
        }
        self.server = AGUIServer(registry, **(defaults | options))

    def model(self) -> FunctionModel:
        async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
            self.seen.append(messages)
            made = _returns(messages)
            call_id = next((key for key in self.calls if key not in made), None)
            if call_id is None:
                yield "done"
                return
            name = self.calls[call_id]
            args = json.dumps(_ARGS.get(name, {}))
            yield {0: DeltaToolCall(name=name, json_args=args, tool_call_id=call_id)}

        return FunctionModel(stream_function=stream)

    async def post(self, run_id: str, messages: list[Any], **extra: Any) -> list[dict[str, Any]]:
        """The events of a run over ``messages``, resuming run ``source`` if it is given."""
        source = extra.pop("source", None)
        route, at = ("endpoint", {}) if source is None else ("resume", {"resume_from": source})
        body = {
            "threadId": "t1",
            "runId": run_id,
            "state": {},
            "messages": messages,
            "tools": [_ASK_USER] if "ask_user" in self.calls.values() else [],
            "context": [],
            "forwardedProps": {},
            **extra,
        }
        request = AuthedAsyncRequestFactory().post(
            "/", json.dumps(body), content_type="application/json"
        )
        return await self._events(await self._view(route)(request, **at))

    async def replay(self) -> list[dict[str, Any]]:
        request = AuthedAsyncRequestFactory().get(
            "/threads/t1/events/?after=0", headers={"Accept": "text/event-stream"}
        )
        return await self._events(await self._view("thread_events")(request, thread_id="t1"))

    async def first_run(self, history: str) -> list[dict[str, Any]]:
        """Run the first turn; the messages a client holds after it, or after a reload."""
        prompt = {"id": "u1", "role": "user", "content": "what does the chart say?"}
        events = await self.post("r1", [prompt])
        (files, note) = _read(self.seen[-1])
        assert files == 1 and note.startswith(_ATTACHED)
        return [prompt, *_held(events)] if history == "posted" else await load_messages("t1")

    async def headless(self, prompt: str, **options: Any) -> Any:
        return await AGUIHeadlessRunner(self.server).run_to_first_stop(
            "helper", prompt, authenticated_user(), timeout=5, **options
        )

    async def snapshot(self, run_id: str) -> list[ModelMessage]:
        store = DefaultStepStore(self.server.headless_request(authenticated_user()))
        kept = await store.latest_snapshot(run_id=run_id)
        assert kept is not None
        return kept.messages

    def _view(self, name: str) -> Any:
        return next(route for route in self.server.urls[0] if route.name == name).callback

    async def _events(self, response: Any) -> list[dict[str, Any]]:
        assert isinstance(response, StreamingHttpResponse), response.content
        async with asyncio.timeout(10):
            chunks = [c if isinstance(c, str) else c.decode() async for c in response]
        lines = "".join(chunks).splitlines()
        return [json.loads(line[6:]) for line in lines if line.startswith("data: ")]


def _held(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The messages a client builds from a run's events."""
    held: dict[str, dict[str, Any]] = {}
    calls: dict[str, dict[str, Any]] = {}
    for event in events:
        kind = event["type"]
        if kind == "TOOL_CALL_START":
            made = {"name": event["toolCallName"], "arguments": ""}
            calls[event["toolCallId"]] = made
            key = event["parentMessageId"]
            turn = held.setdefault(key, {"id": key, "role": "assistant"})
            turn.setdefault("toolCalls", []).append(
                {"id": event["toolCallId"], "type": "function", "function": made}
            )
        elif kind == "TOOL_CALL_ARGS":
            calls[event["toolCallId"]]["arguments"] += event["delta"]
        elif kind == "TOOL_CALL_RESULT":
            held[event["messageId"]] = _result(event)
        elif kind == "TEXT_MESSAGE_START":
            key = event["messageId"]
            held[key] = {"id": key, "role": "assistant", "content": ""}
        elif kind == "TEXT_MESSAGE_CONTENT":
            held[event["messageId"]]["content"] += event["delta"]
    return list(held.values())


def _result(event: dict[str, Any]) -> dict[str, Any]:
    kept = {key: event[key] for key in ("toolCallId", "content")}
    return {"id": event["messageId"], "role": "tool", **kept}


def _notes(messages: list[dict[str, Any]]) -> list[str]:
    """What each message or event answering the reader's call says."""
    return [m["content"] for m in messages if m.get("toolCallId") == "first" and "content" in m]


@readers
@histories
async def test_the_run_after_an_approval_is_told_the_file_is_gone(
    reader: str, history: str
) -> None:
    mount = _Mount(reader, "delete_thing")
    held = await mount.first_run(history)

    await mount.post("r2", held, resume=_APPROVED)

    assert _returns(mount.seen[-1])["second"] == "deleted widget-1"
    assert _read(mount.seen[-1]) == (0, _GONE[reader])


@readers
@histories
async def test_the_run_after_an_ask_user_answer_is_told_the_file_is_gone(
    reader: str, history: str
) -> None:
    mount = _Mount(reader, "ask_user")
    held = await mount.first_run(history)
    answer = {"id": "a2", "role": "tool", "toolCallId": "second", "content": "blue"}

    await mount.post("r2", [*held, answer])

    assert _returns(mount.seen[-1])["second"] == "blue"
    assert _read(mount.seen[-1]) == (0, _GONE[reader])


@readers
@histories
async def test_the_run_of_a_new_message_is_told_the_file_is_gone(reader: str, history: str) -> None:
    mount = _Mount(reader)
    held = await mount.first_run(history)

    await mount.post("r2", [*held, _NEXT])

    assert _read(mount.seen[-1]) == (0, _GONE[reader])


@readers
async def test_a_headless_follow_up_turn_is_told_the_file_is_gone(reader: str) -> None:
    mount = _Mount(reader)
    first = await mount.headless("what does the chart say?")
    assert _read(mount.seen[-1])[0] == 1

    later = await mount.headless("and now?", thread_id=first.thread_id)

    assert later.outcome is RunOutcome.COMPLETED
    assert _read(mount.seen[-1]) == (0, _GONE[reader])


@readers
async def test_a_headless_answer_to_a_parked_question_is_told_the_file_is_gone(
    reader: str,
) -> None:
    mount = _Mount(reader, "ask_user_question", capabilities=[AskUser(answerer=None)])
    first = await mount.headless("what does the chart say?")
    assert first.outcome is RunOutcome.WAITING

    later = await mount.headless("", thread_id=first.thread_id, answers={"second": "blue"})

    assert later.outcome is RunOutcome.COMPLETED
    assert _returns(mount.seen[-1])["second"] == "blue"
    assert _read(mount.seen[-1]) == (0, _GONE[reader])


@readers
async def test_a_resume_from_the_snapshot_still_sends_the_file_and_its_note(reader: str) -> None:
    mount = _Mount(reader, "delete_thing")
    await mount.first_run("posted")
    sent = _read(mount.seen[-1])

    await mount.post("r2", [], source="r1", resume=_APPROVED)

    assert _returns(mount.seen[-1])["second"] == "deleted widget-1"
    assert _read(mount.seen[-1]) == sent
    assert sent[0] == 1 and sent[1].startswith(_ATTACHED)


@readers
@histories
async def test_only_the_model_reads_the_new_note(reader: str, history: str) -> None:
    mount = _Mount(reader)
    held = await mount.first_run(history)
    (note,) = _notes(held)
    assert _read(await mount.snapshot("r1")) == (1, note)

    await mount.post("r2", [*held, _NEXT])

    assert _read(mount.seen[-1]) == (0, _GONE[reader])
    assert _read(await mount.snapshot("r2")) == (0, note)
    assert _notes(await load_messages("t1")) == [note]
    replayed = await mount.replay()
    snapshots = [e["messages"] for e in replayed if e["type"] == "MESSAGES_SNAPSHOT"]
    assert snapshots and all(_notes(messages) == [note] for messages in snapshots)
    assert "no longer attached" not in json.dumps(replayed)
