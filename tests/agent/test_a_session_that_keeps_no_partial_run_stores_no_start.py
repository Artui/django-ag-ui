from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from django.test import RequestFactory
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.policy.audit.null_audit_logger import NullAuditLogger
from pydantic_ai import Agent
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai_harness.step_persistence import InMemoryStepStore, StepPersistence

from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_agent_session import _RecordingStore

_RUN = {
    "threadId": "t1",
    "runId": "r1",
    "messages": [{"id": "u1", "role": "user", "content": "hi"}],
    "tools": [],
    "context": [],
    "state": None,
    "forwardedProps": None,
}


async def _calls_then_fails(messages: list[Any], info: AgentInfo) -> AsyncIterator[Any]:
    if len(messages) > 1:
        raise RuntimeError("the provider is down")
    yield {0: DeltaToolCall(name="note", json_args="{}", tool_call_id="c1")}


def _note() -> str:
    return "noted"


async def test_a_run_that_fails_after_a_step_leaves_the_store_untouched() -> None:
    store = _RecordingStore()
    session = AgentSession(
        Agent(FunctionModel(stream_function=_calls_then_fails), tools=[_note]),
        AGUIAdapter.build_run_input(json.dumps(_RUN).encode()),
        RequestFactory().post("/agent/"),
        deps=AgentDeps(user=None),
        audit_logger=NullAuditLogger(),
        config=build_ag_ui_config(),
        conversation_store=store,
        capabilities=[StepPersistence(store=InMemoryStepStore(), run_id="r1")],
        persist_partial=False,
    )

    wire = "".join([chunk async for chunk in session.stream()])

    assert "TOOL_CALL_RESULT" in wire
    assert "RUN_ERROR" in wire
    assert store.saved == []
