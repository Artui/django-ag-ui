from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import ModelMessage, ModelRequest
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from django_ag_ui.agent import run_owner
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.authed_request_factory import AuthedAsyncRequestFactory


class _Model:
    """Records what each request told it, then answers once ``gate`` opens, or fails."""

    def __init__(self) -> None:
        self.seen: list[list[ModelMessage]] = []
        self.told: list[str] = []
        self.asked = asyncio.Event()
        self.gate = asyncio.Event()
        self.gate.set()
        self.fails = False

    def model(self) -> FunctionModel:
        async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
            self.seen.append(list(messages))
            self.told.append(info.instructions or "")
            yield f"answer {len(self.seen)}"
            self.asked.set()
            await self.gate.wait()
            if self.fails:
                raise RuntimeError("the provider is down")

        return FunctionModel(stream_function=stream)


def _server(model: _Model, *, stored: bool = True) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(),
        model=model.model(),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore() if stored else None,
        step_store=DefaultStepStore,
        run_store=DefaultRunStore(),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=120),
        id="browser",
    )


def _metadata(name: str) -> dict[str, Any]:
    ref = {"id": f"file-{name}", "name": f"{name}.pdf", "mime": "application/pdf", "size": 12}
    return {"attachments": [ref], "host": {"tag": f"tag-{name}"}}


def _attached(name: str, content: Any = None) -> dict[str, Any]:
    """The user message ``name``, carrying a file and a host's own key in its metadata."""
    said = f"ask {name}" if content is None else content
    return {"id": name, "role": "user", "content": said, "metadata": _metadata(name)}


def _plain(name: str) -> dict[str, Any]:
    return {"id": name, "role": "user", "content": f"ask {name}"}


async def _call(server: AGUIServer, route: str, request: Any, **kwargs: Any) -> Any:
    patterns, _, _ = server.urls
    return await next(p.callback for p in patterns if p.name == route)(request, **kwargs)


async def _text(response: Any) -> str:
    assert response.status_code == 200
    return "".join([c if isinstance(c, str) else c.decode() async for c in response])


async def _run(
    server: AGUIServer,
    run_id: str,
    messages: list[dict[str, Any]],
    *,
    thread_id: str = "t1",
    resume: str | None = None,
    fork: str | None = None,
    detach: bool = False,
) -> str:
    """One run through the endpoint, ``resume/`` or ``fork/``, read to its end."""
    body = {
        "threadId": thread_id,
        "runId": run_id,
        "state": {},
        "messages": messages,
        "tools": [],
        "context": [],
        "forwardedProps": {"detach": detach},
    }
    request = AuthedAsyncRequestFactory().post(
        "/agent/", data=json.dumps(body), content_type="application/json"
    )
    route = "resume" if resume else "fork" if fork else "endpoint"
    source = resume or fork
    kwargs = {"resume_from": source} if source else {}
    return await _text(await _call(server, route, request, **kwargs))


async def _read(server: AGUIServer, thread_id: str = "t1") -> list[dict[str, Any]]:
    """The thread as ``threads/<id>/`` answers it, which is what a reloaded page shows."""
    request = AuthedAsyncRequestFactory().get(f"/agent/threads/{thread_id}/")
    response = await _call(server, "thread", request, thread_id=thread_id)
    assert response.status_code == 200
    return json.loads(response.content)["messages"]


async def _cancel(server: AGUIServer) -> None:
    request = AuthedAsyncRequestFactory().post("/agent/threads/t1/cancel/")
    assert (await _call(server, "thread_cancel", request, thread_id="t1")).status_code == 202


async def _replayed(server: AGUIServer) -> list[dict[str, Any]]:
    """The messages a replay of ``t1`` from its start opens with."""
    request = AuthedAsyncRequestFactory().get(
        "/agent/threads/t1/events/?after=0", headers={"Accept": "text/event-stream"}
    )
    response = await _call(server, "thread_events", request, thread_id="t1")
    async for chunk in response:
        text = chunk if isinstance(chunk, str) else chunk.decode()
        for line in text.splitlines():
            if line.startswith("data: ") and '"MESSAGES_SNAPSHOT"' in line:
                return json.loads(line[len("data: ") :])["messages"]
    raise AssertionError("the replay opened with no snapshot")


async def _settled() -> ThreadRunStatus:
    request = AuthedAsyncRequestFactory().get("/")
    for _ in range(400):
        state = await DefaultRunStore().get("t1", request=request)
        if state is not None and state.status is not ThreadRunStatus.RUNNING:
            return state.status
        await asyncio.sleep(0.01)
    raise AssertionError("the run never settled")


def _users(messages: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    return [(m["id"], m.get("metadata")) for m in messages if m["role"] == "user"]


def _files_told(model: _Model) -> list[str]:
    """The files the last request told the model about."""
    return [name for name in ("u1", "u2", "u3") if f"file-{name}" in model.told[-1]]


_U1 = ("u1", _metadata("u1"))
_U2 = ("u2", _metadata("u2"))


@pytest.mark.django_db(transaction=True)
async def test_a_completed_run_keeps_it_for_the_thread_read() -> None:
    server = _server(_Model())

    await _run(server, "r1", [_attached("u1")])

    assert _users(await _read(server)) == [_U1]


@pytest.mark.django_db(transaction=True)
async def test_a_failed_run_keeps_it_for_the_thread_read() -> None:
    model = _Model()
    model.fails = True
    server = _server(model)

    assert "RUN_ERROR" in await _run(server, "r1", [_attached("u1")])

    assert _users(await _read(server)) == [_U1]


@pytest.mark.django_db(transaction=True)
async def test_a_cancelled_run_keeps_it_for_the_thread_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A run looks for a recorded cancel this often.
    monkeypatch.setattr(run_owner, "_WATCH_SECONDS", 0.01)
    model = _Model()
    model.gate.clear()
    server = _server(model)
    running = asyncio.create_task(_run(server, "r1", [_attached("u1")]))
    await asyncio.wait_for(model.asked.wait(), timeout=10)

    await _cancel(server)
    await asyncio.wait_for(running, timeout=20)

    assert _users(await _read(server)) == [_U1]


@pytest.mark.django_db(transaction=True)
async def test_a_second_turn_posted_over_the_thread_read_keeps_it_and_tells_the_agent() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])

    await _run(server, "r2", [*await _read(server), _attached("u2")])

    assert _users(await _read(server)) == [_U1, _U2]
    assert _files_told(model) == ["u1", "u2"]


@pytest.mark.django_db(transaction=True)
async def test_a_detached_run_keeps_it_for_the_thread_read_and_every_replay() -> None:
    model = _Model()
    model.gate.clear()
    server = _server(model)
    running = asyncio.create_task(_run(server, "r1", [_attached("u1")], detach=True))
    await asyncio.wait_for(model.asked.wait(), timeout=10)

    during = await asyncio.wait_for(_replayed(server), timeout=10)
    model.gate.set()
    await asyncio.wait_for(running, timeout=10)
    await _settled()

    assert _users(during) == [_U1]
    assert _users(await asyncio.wait_for(_replayed(server), timeout=10)) == [_U1]
    assert _users(await _read(server)) == [_U1]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_given_only_the_new_turn_keeps_it_in_the_thread() -> None:
    server = _server(_Model())
    await _run(server, "r1", [_attached("u1")])

    await _run(server, "r2", [_attached("u2")], resume="r1")

    assert _users(await _read(server)) == [_U1, _U2]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_given_only_the_new_turn_tells_the_agent_of_the_earlier_file() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])

    await _run(server, "r2", [_plain("u2")], resume="r1")

    assert _files_told(model) == ["u1"]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_and_a_fork_of_it_keep_it_in_their_threads() -> None:
    server = _server(_Model())
    await _run(server, "r1", [_attached("u1")])

    await _run(server, "r2", [_attached("u2")], thread_id="t2", fork="r1")
    await _run(server, "r3", [_plain("u3")], thread_id="t3", fork="r2")

    assert _users(await _read(server, "t2")) == [_U1, _U2]
    assert _users(await _read(server, "t3")) == [_U1, _U2, ("u3", None)]


@pytest.mark.django_db(transaction=True)
async def test_a_fork_and_a_fork_of_it_tell_the_agent_of_the_earlier_files() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])

    await _run(server, "r2", [_attached("u2")], thread_id="t2", fork="r1")
    forked = _files_told(model)
    await _run(server, "r3", [_plain("u3")], thread_id="t3", fork="r2")

    assert (forked, _files_told(model)) == (["u1", "u2"], ["u1", "u2"])


@pytest.mark.django_db(transaction=True)
async def test_the_run_after_a_fork_tells_the_agent_of_the_earlier_file() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])
    await _run(server, "r2", [_plain("u2")], thread_id="t2", fork="r1")

    await _run(server, "r3", [*await _read(server, "t2"), _plain("u3")], thread_id="t2")

    assert _files_told(model) == ["u1"]
    assert _users(await _read(server, "t2")) == [_U1, ("u2", None), ("u3", None)]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_of_an_earlier_run_leaves_out_the_file_of_the_turn_it_cut() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])
    await _run(server, "r2", [_attached("u2")], resume="r1")

    await _run(server, "r3", [_plain("u3")], resume="r1")

    assert _files_told(model) == ["u1"]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_posting_every_turn_tells_the_agent_with_no_thread_stored() -> None:
    model = _Model()
    server = _server(model, stored=False)
    await _run(server, "r1", [_attached("u1")])
    answer = {"id": "a1", "role": "assistant", "content": "answer 1"}

    await _run(server, "r2", [_attached("u1"), answer, _plain("u2")], resume="r1")

    assert _files_told(model) == ["u1"]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_posting_every_turn_tells_the_agent_of_a_file_the_thread_had_cut() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])
    await _run(server, "r2", [_attached("u2")], resume="r1")
    every_turn = [*await _read(server), _plain("u4")]
    await _run(server, "r3", [_plain("u3")], resume="r1")

    await _run(server, "r4", every_turn, resume="r2")

    assert _files_told(model) == ["u1", "u2"]


@pytest.mark.django_db(transaction=True)
async def test_an_edited_message_keeps_only_what_the_edit_carries() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])

    await _run(server, "r2", [_plain("u1")], resume="r1")

    assert _files_told(model) == []
    assert _users(await _read(server)) == [("u1", None)]


@pytest.mark.django_db(transaction=True)
async def test_the_models_messages_hold_none_of_it() -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])
    await _run(server, "r2", [*await _read(server), _attached("u2")])
    await _run(server, "r3", [_plain("u3")], resume="r2")
    await _run(server, "r4", [_plain("u4")], thread_id="t2", fork="r2")

    assert len(model.seen) == 4
    for messages in model.seen:
        requests = [message for message in messages if isinstance(message, ModelRequest)]
        carried = ("django_ag_ui_client_metadata", "django_ag_ui_client_prompts")
        beside = [
            {key: value for key, value in (request.metadata or {}).items() if key not in carried}
            for request in requests
        ]
        held = repr([[request.parts for request in requests], beside])
        assert [word for word in ("file-", ".pdf", "attachments", "tag-") if word in held] == []


@pytest.mark.parametrize("into", ["t1", "t2"])
@pytest.mark.django_db(transaction=True)
async def test_going_back_to_a_turn_the_thread_had_cut_brings_it_back(into: str) -> None:
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])
    await _run(server, "r2", [_attached("u2")], resume="r1")
    await _run(server, "r3", [_plain("u3")], resume="r1")

    source = {"resume": "r2"} if into == "t1" else {"fork": "r2"}
    await _run(server, "r4", [_plain("u4")], thread_id=into, **source)

    assert _users(await _read(server, into)) == [_U1, _U2, ("u4", None)]
    assert _files_told(model) == ["u1", "u2"]


@pytest.mark.django_db(transaction=True)
async def test_two_prompts_of_one_cut_turn_never_swap_what_they_carry() -> None:
    server = _server(_Model())
    await _run(server, "r1", [_plain("u1")])
    await _run(server, "r2", [_attached("u2"), _attached("u3")], resume="r1")
    await _run(server, "r3", [_plain("u5")], resume="r1")

    await _run(server, "r4", [_plain("u4")], resume="r2")

    prompts = [m for m in await _read(server) if m["role"] == "user"]
    assert [(m["content"], m.get("metadata")) for m in prompts] == [
        ("ask u1", None),
        ("ask u2", _metadata("u2")),
        ("ask u3", _metadata("u3")),
        ("ask u4", None),
    ]


@pytest.mark.django_db(transaction=True)
async def test_only_a_user_message_has_its_metadata_carried() -> None:
    model = _Model()
    reply = {"id": "a1", "role": "assistant", "content": "done", "metadata": {"host": "a1"}}

    await _run(_server(model), "r1", [_attached("u1"), reply, _plain("u2")])

    carried = [(m.metadata or {}).get("django_ag_ui_client_metadata") for m in model.seen[0]]
    assert carried == [_metadata("u1"), None, None]


@pytest.mark.django_db(transaction=True)
async def test_the_request_a_provider_is_sent_holds_none_of_the_carried_metadata() -> None:
    sent: list[str] = []

    def refuse(request: httpx.Request) -> httpx.Response:
        sent.append(request.content.decode())
        return httpx.Response(400, json={"error": {"message": "no"}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    provider = OpenAIProvider(api_key="unused", http_client=client)
    model = _Model()
    server = _server(model)
    await _run(server, "r1", [_attached("u1")])
    await _run(server, "r2", [_plain("u2")], resume="r1")
    snapshot_held = [(m.metadata or {}).get("django_ag_ui_client_metadata") for m in model.seen[1]]

    model.model = lambda: OpenAIChatModel("gpt-x", provider=provider)  # ty: ignore[invalid-assignment]
    await _run(_server(model), "r3", [_plain("u3")], resume="r2")

    assert snapshot_held[0] == _metadata("u1")
    (body,) = sent
    assert "ask u1" in body and "ask u3" in body
    assert [w for w in ("tag-", "host", "django_ag_ui", "attachments") if w in body] == []
