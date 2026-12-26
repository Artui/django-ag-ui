from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.test import TestModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.authed_request_factory import AuthedAsyncRequestFactory

# Not in what the client posts, so a replay can only have it from the row the run began on.
_STORED_ONLY = {"id": "c0", "role": "activity", "activityType": "chart", "content": {"n": 1}}


def _route(server: AGUIServer, name: str) -> Any:
    patterns, _, _ = server.urls
    return next(p for p in patterns if p.name == name).callback


async def _drain(response: Any) -> str:
    return "".join([c if isinstance(c, str) else c.decode() async for c in response])


@pytest.mark.django_db(transaction=True)
async def test_the_chat_mounts_replay_opens_with_the_stored_transcript() -> None:
    server = AGUIServer(
        ToolRegistry(),
        model=TestModel(custom_output_text="hello there"),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u-r1", "role": "user", "content": "hi"}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    request = AuthedAsyncRequestFactory().post(
        "/agent/", data=json.dumps(body), content_type="application/json"
    )
    row = Conversation(thread_id="t1", messages=[_STORED_ONLY])
    await DefaultConversationStore().save(row, request=request)
    await asyncio.wait_for(_drain(await _route(server, "endpoint")(request)), timeout=10)

    follow = AuthedAsyncRequestFactory().get(
        "/agent/threads/t1/events/?after=0", headers={"Accept": "text/event-stream"}
    )
    response = await _route(server, "thread_events")(follow, thread_id="t1")
    sse = await asyncio.wait_for(_drain(response), timeout=10)

    events = [json.loads(line[6:]) for line in sse.splitlines() if line.startswith("data: ")]
    assert events[1]["type"] == "MESSAGES_SNAPSHOT"
    assert _STORED_ONLY in events[1]["messages"]
    assert events[-1]["type"] == "RUN_FINISHED"
