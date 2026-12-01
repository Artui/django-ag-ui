from __future__ import annotations

import json
from typing import Any

from django.http import StreamingHttpResponse
from django_service_specs import Parameter, Parameters, PermissionCheck, ServiceSpec
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.spec_tools import SpecToolset
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_server import AGUIServer
from tests.authed_request_factory import AuthedRequestFactory


class _Refuses(PermissionCheck):
    message = "Insufficient permission"

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return False


def _specs(ran: list[int]) -> dict[str, Any]:
    def add_one(*, a: int) -> dict[str, Any]:
        ran.append(a)
        return {"result": a + 1}

    return {
        "add_one": ServiceSpec(
            service=add_one,
            reads=Parameters.of(Parameter("a", "integer", required=True)),
            permissions=[_Refuses()],
            atomic=False,
        )
    }


def _calling_add_one() -> FunctionModel:
    async def stream_fn(messages, info):  # noqa: ANN001, ANN202
        if any(part.part_kind == "tool-return" for part in messages[-1].parts):
            yield "done"
            return
        yield {0: DeltaToolCall(name="add_one", json_args='{"a": 1}', tool_call_id="c1")}

    return FunctionModel(stream_function=stream_fn)


async def _events(response: StreamingHttpResponse) -> list[dict[str, Any]]:
    chunks: list[str] = []
    async for chunk in response.streaming_content:
        chunks.append(chunk if isinstance(chunk, str) else chunk.decode())
    lines = "".join(chunks).splitlines()
    return [json.loads(line[6:]) for line in lines if line.startswith("data: ")]


async def test_a_spec_tools_own_caller_denial_returns_to_the_model_and_the_run_finishes() -> None:
    ran: list[int] = []
    toolset = SpecToolset(_specs(ran), descriptions={"add_one": "Add one."})
    server = AGUIServer(ToolRegistry(), model=_calling_add_one(), service_specs=toolset)
    patterns, _, _ = server.urls
    endpoint = next(pattern.callback for pattern in patterns if pattern.name == "endpoint")
    body = json.dumps(
        {
            "threadId": "t1",
            "runId": "r1",
            "state": {},
            "messages": [{"id": "u1", "role": "user", "content": "add one"}],
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
    )

    events = await _events(
        await endpoint(
            AuthedRequestFactory().post("/agent/", data=body, content_type="application/json")
        )
    )

    types = [event["type"] for event in events]
    assert types[-1] == "RUN_FINISHED"
    assert "RUN_ERROR" not in types
    result = next(event for event in events if event["type"] == "TOOL_CALL_RESULT")
    assert "The add_one tool refused the call" in result["content"]
    assert ran == []
