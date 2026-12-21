from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import FunctionModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, authenticated_user
from tests.mentions.people import People, reference, said

pytestmark = pytest.mark.django_db(transaction=True)


async def _answer(messages: Any, info: Any) -> Any:
    yield "done"


def _server(people: People, **options: Any) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=_answer),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        step_store=DefaultStepStore,
        run_store=DefaultRunStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=120),
        mentions=[people.source()],
        id="helper",
        **options,
    )


async def test_a_headless_runs_resolve_gets_the_runs_user_and_no_session() -> None:
    people, user = People(), authenticated_user()
    runner = AGUIHeadlessRunner(_server(people))

    await runner.run_to_first_stop(
        "helper", "ask", user, timeout=5, prompt_metadata={"mentions": [reference()]}
    )

    [request] = people.requests
    assert request.user is user
    assert not hasattr(request, "session")
    assert people.asked[0][0].id == "42"


async def test_a_queued_runs_resolve_gets_the_runs_user_not_the_browsers_request() -> None:
    people = People()

    class _Late:
        def enqueue(self, spec_name: str, params: Any, *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    server = _server(people, firing_queue=_Late())
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [said("m1", reference())],
        "tools": [],
        "context": [],
        "forwardedProps": {"detach": True},
    }
    posted = AuthedAsyncRequestFactory().post(
        "/agent/", data=json.dumps(body), content_type="application/json"
    )
    posted.session = object()
    endpoint = next(p for p in server.urls[0] if p.name == "endpoint").callback

    assert (await endpoint(posted)).status_code == 200
    assert people.requests == []
    await queue.work()

    [request] = people.requests
    assert request is not posted
    assert request.user.pk == authenticated_user().pk
    assert not hasattr(request, "session")
    assert people.asked[0][0].id == "42"
