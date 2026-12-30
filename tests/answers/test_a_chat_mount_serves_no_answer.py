from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from django.http import HttpRequest, StreamingHttpResponse
from django.test import AsyncRequestFactory
from django_spec_agents import ScopedConversationStore
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer, AnswerSkill, AnswersServer, AnswerSubject
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.authed_request_factory import authenticated_user

pytestmark = pytest.mark.django_db(transaction=True)

_SAID = "the budget was cut"
_FORMS = pytest.mark.parametrize(
    "headers", [{"Accept": "text/event-stream"}, {}], ids=["stream", "page"]
)


class _Site:
    """An answers mount and a chat mount that keep their runs in one store."""

    def __init__(self, **answers: Any) -> None:
        self.visible = True
        config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300)
        shared: dict[str, Any] = {
            "run_store": DefaultRunStore(),
            "csrf_exempt": True,
            "config": config,
        }
        self.answers = AnswersServer(
            ToolRegistry(),
            skills=[AnswerSkill("explain", "Explain {label}.", self._subject)],
            conversation_store=ScopedConversationStore(DefaultConversationStore(), scope="answers"),
            **{"model": TestModel(custom_output_text=_SAID, call_tools=[]), **shared, **answers},
        )
        self.chat = AGUIServer(
            ToolRegistry(),
            conversation_store=ScopedConversationStore(DefaultConversationStore(), scope="chat"),
            step_store=DefaultStepStore,
            model=TestModel(custom_output_text="hello", call_tools=[]),
            **shared,
        )

    def _subject(self, request: HttpRequest, subject_id: str) -> AnswerSubject | None:
        return AnswerSubject("the event", "v1") if self.visible else None

    async def answered(self) -> dict[str, Any]:
        await _sent(self.answers, "answer", {"subject": "42"}, skill="explain")
        status, body = await _sent(self.answers, "answer", skill="explain")
        assert (status, json.loads(body)["text"]) == (200, _SAID)
        return json.loads(body)


async def _sent(
    server: AGUIServer,
    name: str,
    body: Any = None,
    headers: dict[str, str] | None = None,
    **kwargs: str,
) -> tuple[int, str]:
    pattern = next(p for p in server.urls[0] if p.name == name)
    factory, url = AsyncRequestFactory(), "/x/?subject=42&after=0"
    if body is None:
        request = factory.get(url, headers=headers)
    else:
        request = factory.post(url, data=json.dumps(body), content_type="application/json")
    request.user = authenticated_user(pk=1)
    response: Any = pattern.callback(request, **kwargs, **pattern.default_args)
    response = response if hasattr(response, "status_code") else await response
    if not isinstance(response, StreamingHttpResponse):
        return response.status_code, response.content.decode()
    chunks = [c if isinstance(c, str) else c.decode() async for c in response]  # ty: ignore[not-iterable]
    return response.status_code, "".join(chunks)


def _chat(thread_id: str, run_id: str) -> dict[str, Any]:
    prompt = {"id": f"u-{run_id}", "role": "user", "content": "hi"}
    empty = {"tools": [], "context": [], "state": {}, "forwardedProps": {}}
    return {"threadId": thread_id, "runId": run_id, "messages": [prompt], **empty}


@_FORMS
@pytest.mark.parametrize("visible", [True, False], ids=["subject-seen", "subject-refused"])
async def test_a_chat_mount_answers_as_if_an_answer_had_no_run(
    headers: dict[str, str], visible: bool
) -> None:
    site = _Site()
    done = await site.answered()
    site.visible = visible

    status, body = await _sent(
        site.chat, "thread_events", headers=headers, thread_id=done["thread_id"]
    )
    _, unknown = await _sent(site.chat, "thread_events", headers=headers, thread_id="t9")

    assert status == 404
    assert json.loads(body) == {**json.loads(unknown), "thread_id": done["thread_id"]}


@_FORMS
@pytest.mark.parametrize(
    "thread_id",
    [
        "ans-1",
        f"ans-{'a' * 39}",
        f"ans-{'a' * 41}",
        f"ans-{'g' * 40}",
        f"my-ans-{'a' * 40}",
        f"ans-{'a' * 40}\n",
    ],
)
async def test_a_hosts_own_thread_named_nearly_as_an_answer_is_served(
    headers: dict[str, str], thread_id: str
) -> None:
    site = _Site()
    await _sent(site.chat, "endpoint", _chat(thread_id, "r1"))

    status, body = await _sent(site.chat, "thread_events", headers=headers, thread_id=thread_id)

    assert status == 200
    assert "RUN_FINISHED" in body


@_FORMS
async def test_the_answers_mounts_own_routes_still_follow_the_answer(
    headers: dict[str, str],
) -> None:
    site = _Site(thread_events=True)
    done = await site.answered()

    followed = await _sent(site.answers, "answer_events", headers=headers, skill="explain")
    by_thread = await _sent(
        site.answers, "thread_events", headers=headers, thread_id=done["thread_id"]
    )

    assert (followed[0], by_thread[0]) == (200, 200)
    assert "RUN_FINISHED" in followed[1]
    assert "RUN_FINISHED" in by_thread[1]


async def test_no_other_chat_route_gives_an_answer_by_its_thread_or_run() -> None:
    site = _Site()
    done = await site.answered()
    ids = {"thread_id": done["thread_id"], "resume_from": done["run_id"]}
    posted, said = _chat("t1", "r1"), {}

    for pattern in site.chat.urls[0]:
        kwargs = {name: ids.get(name, "x") for name in pattern.pattern.converters}
        for body in (None, posted):
            said[pattern.name, body is None] = await _sent(site.chat, pattern.name, body, **kwargs)

    assert {name for name, _ in said} >= {"resume", "fork", "runs", "threads", "thread_tasks"}
    assert done["run_id"] in said["resume", False][1]
    told = {name: body for name, (_, body) in said.items() if name[0] != "endpoint"}
    assert not [name for name, body in told.items() if _SAID in body or "Explain" in body]


async def test_no_chat_route_gives_an_answer_that_is_still_being_written() -> None:
    spoke, release = asyncio.Event(), asyncio.Event()

    async def held(messages: list[Any], info: Any) -> Any:
        yield _SAID
        spoke.set()
        await release.wait()

    site = _Site(model=FunctionModel(stream_function=held))
    writing = asyncio.create_task(_sent(site.answers, "answer", {"subject": "42"}, skill="explain"))
    await asyncio.wait_for(spoke.wait(), 10)
    running = json.loads((await _sent(site.answers, "answer", skill="explain"))[1])
    assert running["status"] == "running"
    site.visible = False
    ids = {"thread_id": running["thread_id"], "resume_from": running["run_id"]}
    routes = [p for p in site.chat.urls[0] if p.name != "thread_cancel"]
    cancel = [p for p in site.chat.urls[0] if p.name == "thread_cancel"]
    posted, said = _chat(running["thread_id"], "r1"), {}

    for pattern in [*routes, *cancel]:
        kwargs = {name: ids.get(name, "x") for name in pattern.pattern.converters}
        for body in (None, posted):
            said[pattern.name, body is None] = await _sent(site.chat, pattern.name, body, **kwargs)
    release.set()
    await asyncio.wait_for(writing, 10)

    assert said["thread_events", True][0] == 404
    assert said["endpoint", False][0] == 409
    assert running["run_id"] in said["resume", False][1]
    assert not [n for n, (_, body) in said.items() if _SAID in body or "Explain" in body]
