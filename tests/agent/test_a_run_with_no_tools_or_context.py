from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui import ToolRegistry
from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.factories import build_test_agent
from tests.agent.test_queued_browser_start import _Model, _queued, _route
from tests.agent.test_queued_browser_start import _post as _queued_post
from tests.authed_request_factory import AuthedRequestFactory

_LEFT_OUT = object()

_SHAPES = [
    pytest.param("context", None, id="context-null"),
    pytest.param("context", _LEFT_OUT, id="context-left-out"),
    pytest.param("tools", None, id="tools-null"),
    pytest.param("tools", _LEFT_OUT, id="tools-left-out"),
]


def _body(key: str, value: Any, *, detach: bool = False) -> bytes:
    body: dict[str, Any] = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "paint it"}],
        "tools": [],
        "context": [],
        "forwardedProps": {"detach": detach},
        key: value,
    }
    return json.dumps({k: v for k, v in body.items() if v is not _LEFT_OUT}).encode()


def _post(body: bytes) -> Any:
    return AuthedRequestFactory().post("/agent/", data=body, content_type="application/json")


@pytest.mark.parametrize(("key", "value"), _SHAPES)
@pytest.mark.django_db(transaction=True)
async def test_the_run_streams_to_its_end(key: str, value: Any) -> None:
    view = DjangoAGUIView(ToolRegistry(), agent_factory=build_test_agent, csrf_exempt=True)

    response = await view(_post(_body(key, value)))
    chunks = [c async for c in response.streaming_content]  # ty: ignore[unresolved-attribute]
    stream = b"".join(c if isinstance(c, bytes) else c.encode() for c in chunks)

    assert b"RUN_FINISHED" in stream
    assert b"RUN_ERROR" not in stream


@pytest.mark.parametrize(("key", "value"), _SHAPES)
@pytest.mark.django_db(transaction=True)
async def test_a_run_the_server_builds_streams_to_its_end(key: str, value: Any) -> None:
    view = DjangoAGUIView(ToolRegistry(), agent_factory=build_test_agent, csrf_exempt=True)
    request = _post(_body(key, value))

    response = await view.serve(request, AGUIAdapter.build_run_input(request.body))
    chunks = [c async for c in response.streaming_content]  # ty: ignore[unresolved-attribute]
    stream = b"".join(c if isinstance(c, bytes) else c.encode() for c in chunks)

    assert b"RUN_FINISHED" in stream
    assert b"RUN_ERROR" not in stream


@pytest.mark.parametrize(("key", "value"), _SHAPES)
@pytest.mark.django_db(transaction=True)
async def test_a_run_started_later_reads_its_stored_body_the_same(key: str, value: Any) -> None:
    server, queue = _queued(_Model())
    body = _body(key, value, detach=True)

    response = await _route(server, "endpoint")(_queued_post(body))
    assert response.status_code == 200
    [result] = await queue.work()

    assert result.service_result.outcome is RunOutcome.COMPLETED


async def test_null_messages_are_still_refused() -> None:
    view = DjangoAGUIView(ToolRegistry(), agent_factory=build_test_agent, csrf_exempt=True)

    response = await view(_post(_body("messages", None)))

    assert response.status_code == 400
    assert json.loads(response.content) == {"error": "invalid RunAgentInput", "error_count": 1}
