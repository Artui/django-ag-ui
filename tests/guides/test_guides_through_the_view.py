from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from django.core.exceptions import ImproperlyConfigured
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.guides import Guide
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from openai import AsyncOpenAI
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from django_ag_ui import AGUIServer, SkillRegistry
from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.run_context_config import RunContextConfig
from django_ag_ui.constants import A2UI_SCHEMA_CONTEXT_DESCRIPTION
from tests.authed_request_factory import AuthedRequestFactory

_WEEK = Guide(
    "week-first", "Moving a slot.", "Open the week first.", routes=("week",), auto_load=True
)
_AGENDA = Guide("agenda-tips", "Reading the agenda.", "Group by day.", routes=("agenda",))
_DRAG = Guide("drag-help", "Dragging a slot.", "Drag from the handle.", tools=("drag_to_slot",))


def _body(
    route: str | None = None,
    *,
    tools: tuple[str, ...] = (),
    messages: list[dict[str, Any]] | None = None,
    run_id: str = "r1",
    context: tuple[dict[str, str], ...] = (),
) -> bytes:
    place: dict[str, Any] = {"label": "Week"}
    if route is not None:
        place["route_id"] = route
    return json.dumps(
        {
            "threadId": "t1",
            "runId": run_id,
            "state": {},
            "messages": messages or [{"id": "u1", "role": "user", "content": "Move it."}],
            "tools": [
                {"name": name, "description": name, "parameters": {"type": "object"}}
                for name in tools
            ],
            "context": [{"description": "place", "value": json.dumps(place)}, *context],
            "forwardedProps": {},
        }
    ).encode()


class _Seen:
    def __init__(self, *calls: DeltaToolCall) -> None:
        self.infos: list[AgentInfo] = []
        self.messages: list[list[ModelMessage]] = []
        self.calls = list(calls)

    async def __call__(self, messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[Any]:
        self.infos.append(info)
        self.messages.append(list(messages))
        if self.calls:
            yield {0: self.calls.pop(0)}
            return
        yield "Done."

    @property
    def instructions(self) -> str:
        return self.infos[0].instructions or ""


async def _run(server: AGUIServer, body: bytes) -> str:
    request = AuthedRequestFactory().post("/agent/", data=body, content_type="application/json")
    response = await server._view(request)
    chunks = [c if isinstance(c, str) else c.decode() async for c in response.streaming_content]
    return "".join(chunks)


def _server(seen: Any, *guides: Guide, **kwargs: Any) -> AGUIServer:
    return AGUIServer(
        kwargs.pop("registry", ToolRegistry()),
        model=FunctionModel(stream_function=seen),
        csrf_exempt=True,
        guides=guides,
        **kwargs,
    )


def _offered(instructions: str, guide: Guide) -> bool:
    return f"- {guide.name}: {guide.description}" in instructions


@pytest.mark.parametrize(("route", "offered"), [("agenda", True), ("week.day", False)])
async def test_a_routed_guide_is_offered_only_on_its_route(route: str, offered: bool) -> None:
    seen = _Seen()
    await _run(_server(seen, _AGENDA), _body(route))
    assert _offered(seen.instructions, _AGENDA) is offered


@pytest.mark.parametrize(("tools", "offered"), [(("drag_to_slot",), True), ((), False)])
async def test_a_guide_naming_a_client_tool_needs_the_request_to_carry_it(
    tools: tuple[str, ...], offered: bool
) -> None:
    seen = _Seen()
    await _run(_server(seen, _DRAG), _body(tools=tools))
    assert _offered(seen.instructions, _DRAG) is offered


@pytest.mark.parametrize(
    ("a2ui", "catalog", "offered"),
    [(False, True, False), (True, False, False), (True, True, True)],
    ids=["a2ui-off", "not-rendered", "rendered"],
)
async def test_a_guide_naming_the_a2ui_tool_needs_the_run_to_render_a2ui(
    a2ui: bool, catalog: bool, offered: bool
) -> None:
    guide = Guide("a2ui-help", "Drawing a surface.", "Use cards.", tools=("render_a2ui",))
    entry = {
        "description": A2UI_SCHEMA_CONTEXT_DESCRIPTION,
        "value": '{"catalogId":"c1","components":{}}',
    }
    seen = _Seen()
    server = _server(seen, guide, config=build_ag_ui_config(a2ui_enabled=a2ui))
    await _run(server, _body(context=(entry,) if catalog else ()))
    assert _offered(seen.instructions, guide) is offered


@pytest.mark.parametrize(("store", "offered"), [(DefaultAttachmentStore(), True), (None, False)])
async def test_a_guide_naming_read_attachment_needs_an_attachment_store(
    store: Any, offered: bool
) -> None:
    guide = Guide("files", "Reading files.", "Read the attachment.", tools=("read_attachment",))
    seen = _Seen()
    await _run(_server(seen, guide, attachment_store=store), _body())
    assert _offered(seen.instructions, guide) is offered


async def test_a_guide_naming_a_registry_tool_is_offered() -> None:
    registry = ToolRegistry()

    @tool(registry)
    def move_event(event_id: int) -> str:
        return "moved"

    guide = Guide("moving", "Moving events.", "Move it.", tools=("move_event",))
    seen = _Seen()
    await _run(_server(seen, guide, registry=registry), _body())
    assert _offered(seen.instructions, guide)


async def test_an_auto_load_guide_is_in_the_instructions_on_its_route() -> None:
    seen = _Seen()
    await _run(_server(seen, _WEEK), _body("week"))
    assert "# Guide: week-first\n\nOpen the week first." in seen.instructions
    assert not _offered(seen.instructions, _WEEK)


async def test_an_auto_load_guide_over_the_budget_is_left_to_the_catalog() -> None:
    seen = _Seen()
    await _run(_server(seen, _WEEK, guide_budget=10), _body("week"))
    assert "Open the week first." not in seen.instructions
    assert _offered(seen.instructions, _WEEK)


@pytest.mark.parametrize(
    "run_context",
    [
        RunContextConfig(client_context=True, attachment_manifest=True, max_chars=4000),
        RunContextConfig(
            client_context=True, attachment_manifest=True, max_chars=4000, delivery="tool"
        ),
        RunContextConfig(client_context=False, attachment_manifest=False, max_chars=4000),
    ],
    ids=["with-block", "delivery-tool", "no-block"],
)
async def test_guide_text_follows_the_operator_text_on_every_path(
    run_context: RunContextConfig,
) -> None:
    seen = _Seen()
    config = build_ag_ui_config(run_context=run_context)
    server = _server(seen, _WEEK, instructions="Operator rules.", config=config)
    await _run(server, _body("week"))
    operator = seen.instructions.index("Operator rules.")
    guide = seen.instructions.index("Open the week first.")
    fence = seen.instructions.find("<untrusted-client-context>")
    assert operator < guide
    assert fence == -1 or guide < fence


async def test_instructions_for_request_and_guides_both_reach_the_model() -> None:
    seen = _Seen()
    server = _server(
        seen, _WEEK, instructions_for_request=lambda _request: "Tenant-specific rules."
    )
    await _run(server, _body("week"))
    assert "Tenant-specific rules." in seen.instructions
    assert "Open the week first." in seen.instructions


def _openai(captured: list[dict[str, Any]]) -> OpenAIChatModel:
    def answer(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        chunks = [
            {"choices": [{"index": 0, "delta": {"role": "assistant", "content": "Done."}}]},
            {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        ]
        lines = [
            "data: "
            + json.dumps(
                {
                    "id": "c1",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "gpt-test",
                    **chunk,
                }
            )
            for chunk in chunks
        ]
        body = "\n\n".join([*lines, "data: [DONE]"]) + "\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    client = AsyncOpenAI(
        api_key="sk-test",
        base_url="http://provider.test/v1",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )
    return OpenAIChatModel("gpt-test", provider=OpenAIProvider(openai_client=client))


def _system(request: dict[str, Any]) -> str:
    return "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")


async def test_a_route_change_across_two_posts_reaches_the_provider() -> None:
    captured: list[dict[str, Any]] = []
    agenda = Guide(
        "agenda-first", "On the agenda.", "Read the agenda.", routes=("agenda",), auto_load=True
    )
    server = AGUIServer(
        ToolRegistry(), model=_openai(captured), csrf_exempt=True, guides=[_WEEK, agenda]
    )
    await _run(server, _body("week"))
    history = [
        {"id": "u1", "role": "user", "content": "Move it."},
        {"id": "a1", "role": "assistant", "content": "Done."},
        {"id": "u2", "role": "user", "content": "And now?"},
    ]
    await _run(server, _body("agenda", messages=history, run_id="r2"))
    first, second = _system(captured[0]), _system(captured[1])
    assert "Open the week first." in first and "Read the agenda." not in first
    assert "Read the agenda." in second and "Open the week first." not in second


async def test_no_guide_text_reaches_the_event_stream() -> None:
    tips = Guide("tips", "General tips.", "Answer in one line.")
    seen = _Seen(DeltaToolCall(name="load_capability", json_args='{"id": "tips"}'))
    stream = await _run(_server(seen, _WEEK, tips), _body("week"))
    assert "Capability 'tips' loaded" in stream
    assert "RUN_FINISHED" in stream
    assert "Open the week first." not in stream
    assert "Answer in one line." not in stream
    assert "Answer in one line." in repr(seen.messages[-1])


@pytest.mark.parametrize(
    "name", ["summarize", "create-skill", "week-first"], ids=["registry", "bundled", "twice"]
)
def test_a_guide_clashing_with_a_skill_or_guide_is_refused(name: str) -> None:
    skills = SkillRegistry()
    skills.add("summarize", "Summarize")
    clash = Guide(name, "Clash.", "Body.")
    with pytest.raises(ImproperlyConfigured, match=repr(name)):
        AGUIServer(
            ToolRegistry(),
            model=FunctionModel(stream_function=_Seen()),
            skills=skills,
            guides=[_WEEK, clash],
        )


async def test_a_view_with_no_attachment_store_withholds_a_read_attachment_guide() -> None:
    guide = Guide("files", "Reading files.", "Read the attachment.", tools=("read_attachment",))
    seen = _Seen()
    view = DjangoAGUIView(
        ToolRegistry(),
        model=FunctionModel(stream_function=seen),
        csrf_exempt=True,
        attachment_store=None,
        guides=[guide],
    )
    request = AuthedRequestFactory().post("/agent/", data=_body(), content_type="application/json")
    response = await view(request)
    _ = [chunk async for chunk in response.streaming_content]
    assert not _offered(seen.instructions, guide)


async def test_guides_ride_a_factory_built_agent() -> None:
    seen = _Seen()
    server = AGUIServer(
        ToolRegistry(),
        agent_factory=lambda _registry, _config: Agent(FunctionModel(stream_function=seen)),
        csrf_exempt=True,
        guides=[_WEEK],
    )
    await _run(server, _body("week"))
    assert "# Guide: week-first\n\nOpen the week first." in seen.instructions
