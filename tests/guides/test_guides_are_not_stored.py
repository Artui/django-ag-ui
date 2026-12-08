from __future__ import annotations

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.guides import Guide
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui import AGUIServer
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.guides.test_guides_through_the_view import _WEEK, _body, _run, _Seen
from tests.persistence.test_thread_status import _route

pytestmark = pytest.mark.django_db(transaction=True)


async def test_a_stored_thread_read_back_carries_no_guide_text() -> None:
    tips = Guide("tips", "General tips.", "Answer in one line.")
    seen = _Seen(DeltaToolCall(name="load_capability", json_args='{"id": "tips"}'))
    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=seen),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        guides=[_WEEK, tips],
    )
    await _run(server, _body("week"))
    request = AuthedAsyncRequestFactory().get("/agent/threads/t1/")
    response = await _route(server, "thread")(request, thread_id="t1")
    history = response.content.decode()
    assert response.status_code == 200
    assert "Capability 'tips' loaded" in history
    assert "Open the week first." not in history
    assert "Answer in one line." not in history
