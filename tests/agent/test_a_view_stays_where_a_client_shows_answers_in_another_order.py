from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from ag_ui.core import (
    ActivitySnapshotEvent,
    BaseEvent,
)
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai.messages import ToolReturn
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui import AGUIServer
from tests.agent.test_a_run_logs_the_thread_it_began_on import (
    _drain,
    _factory,
    _opening,
    _posted,
    _replayed,
)
from tests.agent.test_events_view import _body, _events, _route, _server
from tests.agent.test_replay_head import _Client
from tests.agent.test_tool_messages_are_stored import said
from tests.stored_messages import load_messages, load_row, save_messages

_FAIL = "fail"


def _view(message_id: str) -> ActivitySnapshotEvent:
    content = {"html": message_id}
    return ActivitySnapshotEvent(message_id=message_id, activity_type="mcp-apps", content=content)


def _prompt(message_id: str, content: str = "go on") -> dict[str, Any]:
    return {"id": message_id, "role": "user", "content": content}


class _Thread:
    """One thread on a mount whose model follows a script, and the client that shows it."""

    def __init__(
        self, *script: Any, sends: list[list[BaseEvent]], slow: int | None = 0, stores: bool = True
    ) -> None:
        self.read: list[Any] = []
        steps, drawn = [*script], [*sends]

        async def send(n: int) -> ToolReturn:
            events = drawn.pop(0) if slow is None else drawn[n]
            await asyncio.sleep(0.03 if n == slow else 0)
            return ToolReturn(return_value=f"sent {n}", metadata=events)

        async def stream(history: list[Any], info: AgentInfo) -> Any:
            self.read.append([_part(part) for message in history for part in message.parts])
            step = steps.pop(0)
            if step == _FAIL:
                raise RuntimeError("the provider went away")
            if isinstance(step, str):
                yield step
                return
            for at, call in enumerate(step):
                yield {
                    at + 1: DeltaToolCall(
                        name="send", json_args=f'{{"n": {at}}}', tool_call_id=call
                    )
                }

        self.server: AGUIServer = _server(
            FunctionModel(stream_function=stream),
            DefaultRunStore() if stores else None,
            toolsets=[FunctionToolset([send])],
            step_store=DefaultStepStore if stores else None,
        )
        self.client = _Client([])

    async def post(self, run_id: str, prompt: dict[str, Any]) -> None:
        """Post the whole thread, less the views, as a client that keeps those to itself does."""
        self.client.messages.append(prompt)
        whole = [m for m in self.client.messages if m["role"] != "activity"]
        self._show(await _posted(self.server, whole, run_id))

    async def resume(self, run_id: str, source: str, prompt: dict[str, Any]) -> None:
        self.client.messages.append(prompt)
        body = json.dumps(json.loads(_body(run_id)) | {"messages": [prompt]})
        request = _factory().post("/agent/", data=body, content_type="application/json")
        self._show(await _drain(await _route(self.server, "resume")(request, resume_from=source)))

    def _show(self, sse: str) -> None:
        for event in _events(sse):
            self.client.add(event)


def _part(part: Any) -> tuple[str, str]:
    said = getattr(part, "content", None)
    return part.part_kind, part.tool_call_id if said is None else said


def _outline(messages: list[dict[str, Any]]) -> list[str]:
    """Each message by its role; a call's answer by the call, a view and a tool's note by its id."""
    return [
        m["toolCallId"]
        if m["role"] == "tool"
        else m["id"]
        if m["role"] in ("activity", "user") or m["id"].startswith("m")
        else m["role"]
        for m in messages
    ]


def _parallel(slow: int = 0, stores: bool = True) -> _Thread:
    sends = [[*said("m0", "note 0"), _view("x0")], [*said("m1", "note 1"), _view("x1")]]
    return _Thread(["c0", "c1"], _FAIL, "one", "two", sends=sends, slow=slow, stores=stores)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stores", [True, False], ids=["with run and step stores", "row only"])
@pytest.mark.parametrize("slow", [0, 1])
async def test_the_views_of_parallel_calls_whose_tools_spoke_stay_after_the_next_turns(
    slow: int, stores: bool
) -> None:
    thread = _parallel(slow, stores)
    await thread.post("r1", _prompt("u1", "draw"))
    row = _outline(await load_messages("t1"))
    shown = _outline(thread.client.messages)

    await thread.post("r2", _prompt("u2"))
    after = await load_messages("t1")
    await thread.post("r3", _prompt("u3"))

    # The row holds a tool's note before the other call's answer, and the client after it.
    assert row.index("m0") - row.index("c0") == 1
    assert shown.index("m0") > max(shown.index("c0"), shown.index("c1"))
    assert _outline(after) == [*shown, "u2", "assistant"]
    assert _outline(await load_messages("t1")) == [*shown, "u2", "assistant", "u3", "assistant"]


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_rejoins_after_parallel_calls_is_sent_their_views() -> None:
    thread = _parallel()
    await thread.post("r1", _prompt("u1", "draw"))
    shown = _outline(thread.client.messages)
    await thread.post("r2", _prompt("u2"))

    assert _outline(_opening(await _replayed(thread.server))) == [*shown, "u2"]


@pytest.mark.django_db(transaction=True)
async def test_a_view_the_host_removed_stays_gone_beside_parallel_calls() -> None:
    thread = _parallel()
    await thread.post("r1", _prompt("u1", "draw"))
    await save_messages("t1", [m for m in await load_row("t1") if m["id"] != "x0"])

    await thread.post("r2", _prompt("u2"))
    await thread.post("r3", _prompt("u3"))

    stored = _outline(await load_messages("t1"))
    assert "x0" not in stored
    assert "x1" in stored


@pytest.mark.django_db(transaction=True)
async def test_the_model_reads_the_posted_thread_of_parallel_calls_and_no_view() -> None:
    thread = _parallel()
    await thread.post("r1", _prompt("u1", "draw"))
    await thread.post("r2", _prompt("u2"))

    assert [part for part in thread.read[-1] if part[1]] == [
        ("user-prompt", "draw"),
        ("tool-call", "c0"),
        ("tool-call", "c1"),
        ("tool-return", "sent 0"),
        ("tool-return", "sent 1"),
        ("user-prompt", "go on"),
    ]


def _repeated() -> _Thread:
    """A thread whose second run, a resume, calls a tool under the call id of the first."""
    sends: Any = [[_view("x1")], [_view("x2")]]
    return _Thread(["c1"], _FAIL, ["c1"], _FAIL, "one", "two", sends=sends, slow=None)


@pytest.mark.django_db(transaction=True)
async def test_the_view_of_a_call_id_repeated_after_a_resume_stays_after_the_next_turns() -> None:
    thread = _repeated()
    await thread.post("r1", _prompt("u1", "draw"))
    await thread.resume("r2", "r1", _prompt("u2", "again"))
    row = _outline(await load_messages("t1"))
    shown = _outline(thread.client.messages)

    await thread.post("r3", _prompt("u3"))
    after = _outline(await load_messages("t1"))
    await thread.post("r4", _prompt("u4"))

    assert row == ["u1", "assistant", "c1", "x1", "u2", "assistant", "c1", "x2"]
    # The client puts the second answer under the first call of that id.
    assert shown == ["u1", "assistant", "c1", "x1", "c1", "u2", "assistant", "x2"]
    assert after == [*shown, "u3", "assistant"]
    assert _outline(await load_messages("t1")) == [*after, "u4", "assistant"]


@pytest.mark.django_db(transaction=True)
async def test_a_removed_view_of_a_repeated_call_id_stays_gone() -> None:
    thread = _repeated()
    await thread.post("r1", _prompt("u1", "draw"))
    await thread.resume("r2", "r1", _prompt("u2", "again"))
    await save_messages("t1", [m for m in await load_row("t1") if m["id"] != "x1"])

    await thread.post("r3", _prompt("u3"))

    stored = _outline(await load_messages("t1"))
    assert "x1" not in stored
    assert "x2" in stored


@pytest.mark.django_db(transaction=True)
async def test_the_model_reads_the_posted_thread_of_a_repeated_call_id_and_no_view() -> None:
    thread = _repeated()
    await thread.post("r1", _prompt("u1", "draw"))
    await thread.resume("r2", "r1", _prompt("u2", "again"))
    await thread.post("r3", _prompt("u3"))

    assert [part for part in thread.read[-1] if part[1]] == [
        ("user-prompt", "draw"),
        ("tool-call", "c1"),
        ("tool-return", "sent 0"),
        ("tool-return", "sent 0"),
        ("user-prompt", "again"),
        ("user-prompt", "go on"),
    ]
