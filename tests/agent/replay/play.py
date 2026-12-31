from __future__ import annotations

import json
from collections.abc import AsyncIterator, Collection
from contextlib import nullcontext
from dataclasses import replace
from itertools import count
from types import SimpleNamespace
from typing import Any

from ag_ui.core import ActivitySnapshotEvent
from django.test import AsyncRequestFactory
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai import FunctionToolset, RunContext, ToolReturn
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall
from pydantic_ai_harness.compaction import SlidingWindowCompaction

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.replay.client_thread import ClientThread
from tests.agent.replay.host_change import HostChange
from tests.agent.replay.killed_worker import KilledWorker
from tests.agent.replay.make_sequence import make_sequence
from tests.agent.replay.older_release import older_release
from tests.agent.replay.painting_model import PaintingModel
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step

_THREAD = "t1"
_OWNERS = count(1)


def _draw(ctx: RunContext[Any]) -> ToolReturn:
    chart = {"of": ctx.tool_call_id}
    event = ActivitySnapshotEvent(
        message_id=f"act-{ctx.tool_call_id}", activity_type="chart", content=chart
    )
    return ToolReturn(return_value="drew", metadata=[event])


def _note() -> str:
    return "noted"


def _send(ctx: RunContext[Any]) -> str:
    ctx.enqueue(f"queued by {ctx.tool_call_id}")
    return "sent"


def _ask() -> str:
    raise CallDeferred(kind="question")


_TOOLS = {"draw": _draw, "note": _note, "send": _send, "ask": _ask}


class _Player:
    """One thread on a mount of its own, and the client that goes on from it."""

    def __init__(self, sequence: Sequence, user: Any) -> None:
        self._user = user
        self._worker = KilledWorker()
        self._script: list[str] = []
        self._run_id, self._called = "", 0
        self._read: list[Any] = []
        self._client: dict[str | None, list[dict[str, Any]]] = {None: []}
        # The run a client goes on from: a refused run leaves it where it was.
        self._stands: dict[str | None, str | None] = {None: None}
        self._before: dict[str, str | None] = {}
        self._answers: dict[str | None, list[dict[str, Any]]] = {}
        self._sent: set[str] = set()
        toolset = FunctionToolset()
        for name, tool in _TOOLS.items():
            toolset.add_function(tool, name=name)
        capabilities: list[Any] = []
        if sequence.keep is not None:
            window = SlidingWindowCompaction(keep_messages=sequence.keep)
            capabilities = [window, CompactionThreshold(tokens=30)]
        paints = any(isinstance(one, Step) and "paint" in one.script for one in sequence.steps)
        self._server = AGUIServer(
            ToolRegistry(),
            model=PaintingModel(stream_function=self._stream),
            csrf_exempt=True,
            conversation_store=self._worker.conversations,
            step_store=self._worker.steps,
            run_store=self._worker.runs if sequence.logs else None,
            toolsets=[toolset],
            capabilities=capabilities,
            config=build_ag_ui_config(
                heartbeat_seconds=0, run_timeout_seconds=300, preserve_file_data=paints
            ),
        )

    async def _stream(self, messages: list[Any], info: Any) -> AsyncIterator[Any]:
        self._read.append([_part(part) for message in messages for part in message.parts])
        word = self._script.pop(0)
        if word == "think":
            yield {0: DeltaThinkingPart(content="hm")}
            word = self._script.pop(0)
        if word == "paint":
            yield f"painted by {self._run_id}".encode()
            word = self._script.pop(0)
        if word == "BREAK":
            yield f"half {self._run_id}"
        if word in ("BREAK", "FAIL"):
            self._worker.gone = self._worker.killed
            raise RuntimeError("the provider is down")
        if word in _TOOLS:
            self._called += 1
            name = f"{self._run_id}-c{self._called}"
            yield {1: DeltaToolCall(name=word, json_args="{}", tool_call_id=name)}
        else:
            yield word

    def _view(self, name: str) -> Any:
        return next(route for route in self._server.urls[0] if route.name == name).callback

    async def _posted(self, step: Step, source: str | None) -> Any:
        messages = step.posted
        if step.whole:
            shown = ("user", "assistant", "tool")
            held = [message for message in self._client[source] if message["role"] in shown]
            messages = [*held, *messages]
        body = {
            "threadId": _THREAD,
            "runId": step.run_id,
            "state": {},
            "tools": [],
            "context": [],
            "messages": messages,
            "forwardedProps": {},
        }
        request = AsyncRequestFactory().post(
            "/agent/", data=json.dumps(body), content_type="application/json"
        )
        request.user = self._user
        if source is None or step.whole:
            return await self._view("endpoint")(request)
        return await self._view("resume")(request, resume_from=source)

    def _past(self, passed: str | None, posted: list[Any], source: str | None) -> list[Any]:
        """The post to ``source``, with the answers ``passed`` was sent and only those it holds."""
        thread, names = self._client[source], {message["id"] for message in posted}
        sent = self._answers.get(passed, [])
        posted = [*(m for m in sent if m["id"] not in names), *posted]
        calls = [call["id"] for message in thread for call in message.get("toolCalls") or ()]
        return [m for m in posted if m["role"] == "user" or m["toolCallId"] in calls] or posted

    def skip(self, step: Step) -> dict[str, Any]:
        source = self._stands[step.run_id] = self._stands[step.source]
        # The run after two such runs answers what the first of them was asked.
        posted = (
            step.posted if source == step.source else self._past(step.source, step.posted, source)
        )
        self._answers[step.run_id] = [m for m in posted if m["role"] == "tool"]
        return {"run": step.run_id, "took": "ran"}

    async def run(self, step: Step, *, kills: bool) -> dict[str, Any]:
        source = self._stands[step.source]
        if source != step.source:
            step = replace(step, posted=self._past(step.source, step.posted, source))
        killed = step.killed and kills
        self._worker.killed, self._worker.gone = killed, False
        self._script, self._run_id, self._called = list(step.script), step.run_id, 0
        self._read = []
        response = await self._posted(step, source)
        passed: list[str] = []
        # A run that never reached its first request left nothing to resume.
        while response.status_code == 404 and source is not None:
            passed.append(source)
            source = self._before[source]
            step = replace(step, posted=self._past(passed[-1], step.posted, source))
            response = await self._posted(step, source)
        self._answers[step.run_id] = [m for m in step.posted if m["role"] == "tool"]
        chunks = [chunk async for chunk in response] if response.streaming else []
        self._worker.killed = self._worker.gone = False
        lines = b"".join(chunks).decode().splitlines()
        events = [json.loads(line[6:]) for line in lines if line.startswith("data: ")]
        outcome: dict[str, Any] = {"run": step.run_id, "took": "ran", "read": self._read}
        if not self._read:
            self._stands[step.run_id] = source
            said = next((e.get("message") for e in events if e["type"] == "RUN_ERROR"), None)
            outcome["took"] = f"refused {response.status_code} {said}"
        else:
            self._stands[step.run_id] = step.run_id
            self._before[step.run_id] = source
            self._client[step.run_id] = self._shown(step, source, events)
        stored = await self._stored()
        outcome["left"] = stored["thread"]
        if not killed:
            outcome |= stored
        if passed:
            outcome["passed"] = passed
        refused = [run for run in passed if await self._left_steps(run)]
        if refused:
            outcome["refused"] = refused
        return outcome

    async def _left_steps(self, run_id: str) -> bool:
        """Whether the step store holds anything of the run, so that it could be resumed."""
        request = AsyncRequestFactory().get("/")
        request.user = self._user
        steps = self._worker.steps(request)
        return await steps.latest_snapshot(run_id=run_id, include_interrupted=True) is not None

    def _shown(self, step: Step, source: str | None, events: list[Any]) -> list[dict[str, Any]]:
        held, names = self._client[source], {message["id"] for message in step.posted}
        at = next((i for i, message in enumerate(held) if message["id"] in names), len(held))
        thread = ClientThread([*held[:at], *step.posted])
        for event in events:
            thread.add(event)
            self._sent.add(event.get("messageId") or event.get("parentMessageId") or "")
        self._sent.update(message["id"] for message in thread.messages)
        return thread.messages

    async def change(self, change: HostChange) -> dict[str, Any]:
        """Save the thread as the host's own code changes it."""
        request = AsyncRequestFactory().get("/")
        request.user = self._user
        held = await self._worker.conversations.load(_THREAD, request=request)
        messages = change.apply([*held.messages]) if held is not None else None
        if held is None or messages is None:
            return {"run": "host", "took": "no target"}
        await self._worker.conversations.save(replace(held, messages=messages), request=request)
        return {"run": "host", "took": str(change), "left": (await self._stored())["thread"]}

    async def _stored(self) -> dict[str, Any]:
        request = AsyncRequestFactory().get(f"/agent/threads/{_THREAD}/")
        request.user = self._user
        response = await self._view("thread")(request, thread_id=_THREAD)
        messages = json.loads(response.content).get("messages", [])
        # The ids are the server's own, so what counts is whether the client knows each one.
        return {
            "thread": [_message(message) for message in messages],
            "strange": [i for i, m in enumerate(messages) if m["id"] not in self._sent],
        }


def _part(part: Any) -> list[str]:
    """What one part tells the model, without its ids and times."""
    said = getattr(part, "content", None)
    if not isinstance(said, str):
        said = getattr(part, "tool_call_id", "") if said is None else str(said)
    return [part.part_kind, said]


def _message(message: dict[str, Any]) -> dict[str, Any]:
    """The stored message without its id and those of the messages an activity holds."""
    kept = {key: value for key, value in message.items() if key != "id" and value is not None}
    content = kept.get("content")
    if message["role"] == "activity" and isinstance(content.get("messages"), list):
        kept["content"] = {**content, "messages": [_message(held) for held in content["messages"]]}
    return kept


async def play(
    mode: str, seed: int, *, kills: bool = True, skipped: Collection[str] = ()
) -> list[dict[str, Any]]:
    owner = next(_OWNERS)
    user = SimpleNamespace(is_authenticated=True, pk=owner, username=f"u{owner}")
    sequence = make_sequence(mode, seed)
    player = _Player(sequence, user)
    outcomes = []
    for at, step in enumerate(sequence.steps):
        try:
            if isinstance(step, HostChange):
                outcomes.append(await player.change(step))
            elif step.run_id in skipped:
                outcomes.append(player.skip(step))
            else:
                with older_release() if at < sequence.older else nullcontext():
                    outcomes.append(await player.run(step, kills=kills))
        except Exception as error:
            run = "host" if isinstance(step, HostChange) else step.run_id
            outcomes.append({"run": run, "took": f"raised {type(error).__name__}"})
            break
    return outcomes


__all__ = ["play"]
