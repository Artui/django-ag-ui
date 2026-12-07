from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from tests.agent.test_mcp_apps_connector_views import (  # noqa: F401
    _run,
    _stored_view,
    _streamed_view,
    wire,
)
from tests.agent.test_stored_ids_match_the_stream import _Store

pytestmark = pytest.mark.django_db(transaction=True)


def _failing_model() -> Any:
    async def stream(messages: list[Any], info: AgentInfo) -> Any:
        last = messages[-1]
        if isinstance(last, ModelRequest) and any(
            isinstance(part, ToolReturnPart) for part in last.parts
        ):
            raise RuntimeError("provider down")
        yield {
            0: DeltaToolCall(name="remote__board", json_args='{"word": "hi"}', tool_call_id="c1")
        }

    return FunctionModel(stream_function=stream)


def test_a_run_that_fails_after_its_view_still_stores_the_view(
    monkeypatch: pytest.MonkeyPatch, wire: Any
) -> None:
    store = _Store()
    frames = _run(
        views=True,
        monkeypatch=monkeypatch,
        wire=wire,
        conversation_store=store,
        model=_failing_model(),
    )
    assert any(frame["type"] == "RUN_ERROR" for frame in frames)
    assert _stored_view(store) == _streamed_view(frames)
