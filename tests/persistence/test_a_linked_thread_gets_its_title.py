from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai.models.test import TestModel

from django_ag_ui import ToolRegistry
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user

_PARENT = ThreadRef("t-parent", "planner")
_LINEAGE = ChildLineageRecord(root=_PARENT, depth=1, tools=[], gated=[])


async def _listed(server: AGUIServer) -> dict[str, Any]:
    patterns, _, _ = server.urls
    [route] = [p for p in patterns if str(p.pattern) == "threads/"]
    response = await route.callback(AuthedAsyncRequestFactory().get("/agent/threads/"))
    [row] = json.loads(response.content)["threads"]
    return row


async def _settled(server: AGUIServer, thread_id: str) -> None:
    request = server.headless_request(authenticated_user())
    for _ in range(300):
        state = await DefaultRunStore().get(thread_id, request=request)
        if state is not None and state.status is not ThreadRunStatus.RUNNING:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the run never settled")


@pytest.mark.django_db(transaction=True)
async def test_a_childs_thread_is_titled_from_its_first_user_message() -> None:
    server = AGUIServer(
        ToolRegistry(),
        model=TestModel(custom_output_text="A long answer"),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        step_store=DefaultStepStore,
        run_store=DefaultRunStore(),
        config=build_ag_ui_config(heartbeat_seconds=0),
        id="helper",
        inbound_queue=DefaultInboundQueue(),
    )

    started = await AGUIHeadlessRunner(server).start(
        "helper",
        "Find the late invoices",
        authenticated_user(),
        timeout=5,
        thread_id="t-child",
        parent=_PARENT,
        lineage=_LINEAGE,
    )
    await _settled(server, started.thread_id)

    row = await _listed(server)
    assert row["parent"] == {"thread_id": "t-parent", "scope": "planner"}
    assert (row["title"], row["preview"]) == ("Find the late invoices", "A long answer")
