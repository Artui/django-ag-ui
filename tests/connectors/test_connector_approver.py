from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.test import RequestFactory
from django_spec_agents import ApprovalReviewerConfig, GrantedApprovals, ReviewedApprovals
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.connectors import ConnectorMount
from tests.agent.test_agui_view import _drain
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.connectors.test_connector_runs import _frames, _resolver
from tests.skillapp.models import Tenant
from tests.skillapp.people import member

pytestmark = pytest.mark.django_db(transaction=True)

_TOOL = "linear___lookup"


async def _reviewer_says_no(messages: list[Any], info: AgentInfo) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"response": "no"})])


async def _calls_once(messages: list[Any], info: AgentInfo) -> Any:
    if any(isinstance(part, ToolReturnPart) for m in messages for part in m.parts):
        yield "done"
    else:
        yield {0: DeltaToolCall(name=_TOOL, json_args='{"query": "q"}', tool_call_id="c1")}


async def _run_answered_by(
    monkeypatch: pytest.MonkeyPatch, capability: Any
) -> list[dict[str, Any]]:
    monkeypatch.setattr("django_ag_ui.connectors.run_connectors.connector_toolsets", _resolver([]))
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    await sync_to_async(connector)(acme, "Linear", ann, url="https://linear.example/mcp")
    mount = ConnectorMount(TenantConnectorPolicy(), MemoryStore(), FakeFlow())
    view = DjangoAGUIView(
        ToolRegistry(),
        model=FunctionModel(stream_function=_calls_once),
        connectors=mount,
        capabilities=[capability],
        csrf_exempt=False,
    )
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "look it up"}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    request = RequestFactory().post("/agent/", data=body, content_type="application/json")
    request.user = ann
    return _frames(await _drain(await view(request)))


def _refused(frames: list[dict[str, Any]], mark: str) -> None:
    results = [frame for frame in frames if frame["type"] == "TOOL_CALL_RESULT"]
    assert [frame["toolCallId"] for frame in results] == ["c1"]
    assert f"Only the user can approve {_TOOL}, not {mark}" in results[0]["content"]
    assert "found q" not in results[0]["content"]


async def test_a_connector_tool_call_approved_by_a_routine_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames = await _run_answered_by(monkeypatch, GrantedApprovals([_TOOL], "routine:7"))
    _refused(frames, "routine:7")


async def test_a_connector_tool_call_approved_by_a_reviewer_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = ApprovalReviewerConfig(
        model=FunctionModel(_reviewer_says_no), question="Is this risky?", tools="all"
    )
    frames = await _run_answered_by(monkeypatch, ReviewedApprovals(config))
    _refused(frames, "reviewer:")
