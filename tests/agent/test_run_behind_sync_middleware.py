from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import django
import pytest
from django.core.asgi import get_asgi_application
from django.http import HttpRequest, HttpResponse
from django.test import AsyncClient, override_settings
from django.urls import path
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import FunctionModel

from django_ag_ui import AnswerSkill, AnswersServer, AnswerSubject
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.authed_request_factory import authenticated_user

_TIMEOUT = 10


class _SyncOnlyMiddleware:
    """Sync-only, so Django reaches the async view through ``async_to_sync``."""

    sync_capable = True
    async_capable = False

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.user = authenticated_user()
        return self.get_response(request)


_BEHIND_IT = [f"{__name__}._SyncOnlyMiddleware"]


class _Model:
    """Says one thing, then holds the end until ``release`` is set."""

    def __init__(self, *, hold: bool = False) -> None:
        self.calls = 0
        self.release = asyncio.Event()
        if not hold:
            self.release.set()

    def model(self) -> FunctionModel:
        async def stream_fn(messages: list[Any], info: Any) -> Any:
            self.calls += 1
            yield "the answer"
            await self.release.wait()

        return FunctionModel(stream_function=stream_fn)


class _FinishSignallingStore(DefaultRunStore):
    """Says when a run ended: polling the rows locks in-memory SQLite and fails its writes."""

    def __init__(self) -> None:
        super().__init__()
        self.finished = asyncio.Event()

    async def finish(self, *args: Any, **kwargs: Any) -> bool:
        ended = await super().finish(*args, **kwargs)
        self.finished.set()
        return ended


def _urlconf(server: Any) -> type:
    return type("Urls", (), {"urlpatterns": [path("agent/", server.urls)]})


def _chat_server(model: _Model, store: DefaultRunStore) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(),
        model=model.model(),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=store,
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )


def _run_input(*, detach: bool = False) -> dict[str, Any]:
    return {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "hi"}],
        "tools": [],
        "context": [],
        "forwardedProps": {"detach": True} if detach else {},
    }


async def _drain(response: Any) -> str:
    return b"".join([chunk async for chunk in response.streaming_content]).decode()


async def _stored_types() -> list[str]:
    return [row.event["type"] async for row in StoredRunEvent.objects.order_by("seq")]


@pytest.mark.django_db(transaction=True)
async def test_a_stored_chat_run_behind_a_sync_only_middleware_is_logged_to_its_end() -> None:
    model, store = _Model(), _FinishSignallingStore()
    with override_settings(
        MIDDLEWARE=_BEHIND_IT, ROOT_URLCONF=_urlconf(_chat_server(model, store))
    ):

        async def run() -> list[str]:
            response = await AsyncClient().post(
                "/agent/", data=_run_input(), content_type="application/json"
            )
            assert response.status_code == 200
            await _drain(response)
            await store.finished.wait()
            return await _stored_types()

        types = await asyncio.wait_for(run(), _TIMEOUT)

    assert model.calls == 1
    assert types[0] == "RUN_STARTED"
    assert types[-1] == "RUN_FINISHED"


@pytest.mark.django_db(transaction=True)
async def test_a_stored_answer_run_behind_a_sync_only_middleware_is_served_done() -> None:
    model, store = _Model(), _FinishSignallingStore()
    server = AnswersServer(
        ToolRegistry(),
        skills=[AnswerSkill("explain", "Explain {label}.", lambda r, s: AnswerSubject(s, "v1"))],
        model=model.model(),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=store,
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    with override_settings(MIDDLEWARE=_BEHIND_IT, ROOT_URLCONF=_urlconf(server)):

        async def run() -> tuple[int, dict[str, Any]]:
            client = AsyncClient()
            response = await client.post(
                "/agent/answers/explain/", data={"subject": "42"}, content_type="application/json"
            )
            assert response.status_code == 200
            await _drain(response)
            await store.finished.wait()
            while True:
                got = await client.get("/agent/answers/explain/?subject=42")
                if got.status_code != 200 or got.json()["status"] != "running":
                    return got.status_code, got.json()
                await asyncio.sleep(0.01)

        status, body = await asyncio.wait_for(run(), _TIMEOUT)

    assert model.calls == 1
    assert (status, body["status"]) == (200, "done")


@pytest.mark.skipif(django.VERSION < (5, 0), reason="4.2 reads no disconnect while streaming")
@pytest.mark.django_db(transaction=True)
async def test_a_detached_run_outlives_its_reader_behind_a_sync_only_middleware() -> None:
    model, store = _Model(hold=True), _FinishSignallingStore()
    body = json.dumps(_run_input(detach=True)).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/agent/",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ],
    }
    spoke = asyncio.Event()
    requests = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict[str, Any]:
        if requests:
            return requests.pop()
        await spoke.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if b"the answer" in message.get("body", b""):
            spoke.set()

    with override_settings(
        MIDDLEWARE=_BEHIND_IT, ROOT_URLCONF=_urlconf(_chat_server(model, store))
    ):

        async def run() -> list[str]:
            await get_asgi_application()(scope, receive, send)
            model.release.set()
            await store.finished.wait()
            return await _stored_types()

        types = await asyncio.wait_for(run(), _TIMEOUT)

    assert types[-1] == "RUN_FINISHED"
