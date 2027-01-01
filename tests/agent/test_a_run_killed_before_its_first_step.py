from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from django.test import AsyncRequestFactory, RequestFactory
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.policy.audit.null_audit_logger import NullAuditLogger
from pydantic_ai import Agent
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai_harness.step_persistence import InMemoryStepStore, StepPersistence

from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.is_start_save import is_start_save
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played
from tests.agent.test_agent_session import _RecordingStore
from tests.patch_saves import patch_saves

pytestmark = pytest.mark.django_db(transaction=True)


def _reworded(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**m, "content": "u2 edited"} if m["id"] == "u2" else m for m in messages]


@pytest.mark.parametrize("keep", [None, 2])
async def test_the_run_before_keeps_what_a_host_changed(keep: int | None) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.host(_reworded)
    await played.run("r2", "r1", "u3", "ask KILLED")

    await played.run("r3", "r1", "u4", "Done")

    assert played.told() == "u1 A0 u2* A1 u4 Done"


@pytest.mark.parametrize("keep", [None, 2])
async def test_with_no_run_store_the_call_it_asked_can_be_answered(keep: int | None) -> None:
    played = _Played(keep=keep, logs=False)
    await played.run("r0", None, "u1", "note note A0")
    await played.run("r1", "r0", "u2", "note ask")
    await played.host(_reworded)
    await played.run("r2", "r1", "r1-c2? u3", "ask KILLED")

    await played.run("r3", "r2", "u4 r2-c1?", "Done")

    calls = "r0-c1 =r0-c1 r0-c2 =r0-c2"
    answered = "r1-c1 =r1-c1 r1-c2 =r1-c2"
    assert played.told() == f"u1 {calls} A0 u2* {answered} u3 r2-c1 u4 =r2-c1 Done"


async def test_the_thread_is_saved_at_the_first_request_and_at_the_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    played = _Played()
    store = played._player._worker.conversations
    saves: list[tuple[bool, list[str]]] = []

    async def seen(save: Any, conversation: Any, **options: Any) -> Any:
        shown = [m["role"] for m in conversation.messages if m["role"] != "activity"]
        saves.append((is_start_save(conversation), shown))
        return await save(conversation, **options)

    patch_saves(monkeypatch, seen, store)

    await played.run("r0", None, "u1", "draw draw A0")

    calls = ["assistant", "tool"] * 2
    assert saves == [(True, ["user"]), (False, ["user", *calls, "assistant"])]


def _dies_once_its_row_is_saved(monkeypatch: pytest.MonkeyPatch, played: _Played) -> None:
    """The worker dies as soon as the row of a run's start is stored: nothing later is kept."""
    worker = played._player._worker
    append = worker.runs.append

    async def saved(save: Any, conversation: Any, **options: Any) -> Any:
        stored = await save(conversation, **options)
        worker.gone = worker.gone or (worker.killed and is_start_save(conversation))
        return stored

    async def appended(run_id: str, events: Any, **options: Any) -> Any:
        return None if worker.gone else await append(run_id, events, **options)

    patch_saves(monkeypatch, saved, worker.conversations)
    monkeypatch.setattr(worker.runs, "append", appended)


@pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])
async def test_a_kill_once_the_row_is_saved_leaves_the_prompt_and_a_request_to_resume_from(
    monkeypatch: pytest.MonkeyPatch, logs: bool
) -> None:
    played = _Played(logs=logs)
    _dies_once_its_row_is_saved(monkeypatch, played)
    await played.run("r0", None, "u1", "A0")

    await played.run("r1", "r0", "u2", "note A1 KILLED")

    row = (await played._player._stored())["thread"]
    assert [m["content"] for m in row] == ["u1", "A0", "u2"]
    request = AsyncRequestFactory().get("/")
    request.user = played.user
    steps = played._player._worker.steps(request)
    assert await steps.latest_snapshot(run_id="r1") is not None
    await played.run("r2", "r1", "u3", "Done")
    assert played.told() == "u1 A0 u2 u3 Done"


async def _calls_then_fails(messages: list[Any], info: AgentInfo) -> AsyncIterator[Any]:
    if len(messages) > 1:
        raise RuntimeError("the provider is down")
    yield {0: DeltaToolCall(name="note", json_args="{}", tool_call_id="c1")}


def _note() -> str:
    return "noted"


def _session(
    model: Any, conversations: Any, steps: InMemoryStepStore, **options: Any
) -> AgentSession:
    posted = {
        "threadId": "t1",
        "runId": "r1",
        "messages": [{"id": "u1", "role": "user", "content": "hi"}],
        "tools": [],
        "context": [],
        "state": None,
        "forwardedProps": None,
    }
    return AgentSession(
        Agent(FunctionModel(stream_function=model), tools=[_note]),
        AGUIAdapter.build_run_input(json.dumps(posted).encode()),
        RequestFactory().post("/agent/"),
        deps=AgentDeps(user=None),
        audit_logger=NullAuditLogger(),
        config=build_ag_ui_config(),
        conversation_store=conversations,
        capabilities=[StepPersistence(store=steps, run_id="r1")],
        **options,
    )


async def test_a_session_that_keeps_no_partial_run_stores_nothing_at_its_first_step() -> None:
    store = _RecordingStore()
    session = _session(_calls_then_fails, store, InMemoryStepStore(), persist_partial=False)

    wire = "".join([chunk async for chunk in session.stream()])

    assert "TOOL_CALL_RESULT" in wire
    assert "RUN_ERROR" in wire
    assert store.saved == []


async def test_the_request_it_keeps_is_a_copy_that_the_run_does_not_change() -> None:
    steps = InMemoryStepStore()

    async def changes_what_it_reads(messages: list[Any], info: AgentInfo) -> AsyncIterator[Any]:
        messages[0].parts[0].content = "changed"
        yield "hello"

    session = _session(changes_what_it_reads, _RecordingStore(), steps)
    [chunk async for chunk in session.stream()]

    first = steps._snapshots["r1"][0]
    assert [part.content for part in first.messages[0].parts] == ["hi"]
