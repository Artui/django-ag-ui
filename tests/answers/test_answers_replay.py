from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from django.http import HttpRequest
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_ag_ui import AnswerSkill, AnswersServer, AnswerSubject
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.authed_request_factory import authenticated_user

_ROUTES = ["answer_events", "thread_events"]
# In neither the run's input nor its log, so a replay can only have it from the stored row.
_STORED_ONLY = {"id": "stored-only", "role": "assistant", "content": "kept in the row"}


class _Model:
    """Answers ``answer N`` on its Nth call and keeps the messages each call was given."""

    def __init__(self) -> None:
        self.calls: list[list[Any]] = []

    def model(self) -> FunctionModel:
        async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
            self.calls.append(list(messages))
            yield f"answer {len(self.calls)}"

        return FunctionModel(stream_function=stream_fn)


def _server(model: _Model) -> AnswersServer:
    def subject(request: HttpRequest, subject_id: str) -> AnswerSubject:
        return AnswerSubject(f"Event {subject_id}", "v1", None)

    return AnswersServer(
        ToolRegistry(),
        skills=[AnswerSkill("explain", "Explain {label}.", subject)],
        model=model.model(),
        csrf_exempt=True,
        run_store=DefaultRunStore(),
        conversation_store=DefaultConversationStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )


def _route(server: AnswersServer, name: str) -> Any:
    patterns, _, _ = server.urls
    return next(p for p in patterns if p.name == name).callback


async def _drain(response: Any) -> str:
    return "".join([c if isinstance(c, str) else c.decode() async for c in response])


async def _answered(server: AnswersServer, **body: Any) -> str:
    """Runs one answer to its stored end and returns its thread id."""
    factory = AsyncRequestFactory()
    post = factory.post(
        "/answers/explain/",
        data=json.dumps({"subject": "42", **body}),
        content_type="application/json",
    )
    post.user = authenticated_user()
    response = await _route(server, "answer")(post, skill="explain")
    await asyncio.wait_for(_drain(response), timeout=10)
    for _ in range(300):
        get = factory.get("/answers/explain/?subject=42")
        get.user = authenticated_user()
        current = json.loads((await _route(server, "answer")(get, skill="explain")).content)
        if current["status"] == "done":
            return current["thread_id"]
        await asyncio.sleep(0.01)
    raise AssertionError("the answer never settled")


async def _snapshot(server: AnswersServer, route: str, thread_id: str) -> list[dict[str, Any]]:
    """The messages a finished run's replay opens with, on either follow route."""
    headers = {"Accept": "text/event-stream"}
    if route == "answer_events":
        path, kwargs = "/answers/explain/events/?subject=42", {"skill": "explain", "follow": True}
    else:
        path, kwargs = f"/answers/threads/{thread_id}/events/", {"thread_id": thread_id}
    request = AsyncRequestFactory().get(path, headers=headers)
    request.user = authenticated_user()
    response = await _route(server, route)(request, **kwargs)
    sse = await asyncio.wait_for(_drain(response), timeout=10)
    events = [json.loads(line[6:]) for line in sse.splitlines() if line.startswith("data: ")]
    assert [events[1]["type"], events[-1]["type"]] == ["MESSAGES_SNAPSHOT", "RUN_FINISHED"]
    return events[1]["messages"]


async def _add_to_row(thread_id: str, *, written_by: str | None = None) -> None:
    """Adds the stored-only message ahead of the record, and may move the row to another run."""
    row = await StoredConversation.objects.aget(thread_id=thread_id)
    *messages, record = row.messages
    if written_by is not None:
        record["metadata"]["answer_record"]["run_id"] = written_by
    row.messages = [*messages, _STORED_ONLY, record]
    await row.asave(update_fields=["messages"])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", _ROUTES)
async def test_a_replay_opens_with_the_row_its_run_wrote(route: str) -> None:
    server = _server(_Model())
    thread_id = await _answered(server)
    await _add_to_row(thread_id)

    messages = await _snapshot(server, route, thread_id)

    assert _STORED_ONLY in messages


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("route", _ROUTES)
async def test_a_replay_drops_a_row_another_run_wrote(route: str) -> None:
    server = _server(_Model())
    thread_id = await _answered(server)
    await _add_to_row(thread_id, written_by="another-run")

    messages = await _snapshot(server, route, thread_id)

    assert _STORED_ONLY["id"] not in [m["id"] for m in messages]


@pytest.mark.django_db(transaction=True)
async def test_a_regenerates_model_input_carries_no_previous_answer() -> None:
    model = _Model()
    server = _server(model)
    await _answered(server)

    await _answered(server, regenerate=True)

    assert len(model.calls) == 2
    [request] = model.calls[1]
    assert isinstance(request, ModelRequest)
    assert [p.content for p in request.parts if isinstance(p, UserPromptPart)] == [
        "Explain Event 42."
    ]
    assert "answer 1" not in repr(model.calls[1])
