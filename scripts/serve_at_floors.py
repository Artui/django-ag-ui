from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
import tomllib
from collections.abc import AsyncIterator
from importlib.metadata import version
from pathlib import Path
from typing import Any

import django
from django.conf import settings
from django.core.management import call_command
from django.test import AsyncClient
from django.urls import path
from pydantic_ai import Agent, FunctionToolset, RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui import AGUIServer, ToolRegistry, tool

# Filled once Django is set up; ``ROOT_URLCONF`` is this module.
urlpatterns: list[Any] = []

_PLAIN, _TOOL, _DELIVERY = "say hello", "double four", "ask the helper"


def _check_the_floor() -> None:
    """Exit unless slim is installed at the declared floor, where ``2.69`` means ``2.69.0``."""
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    dependencies = tomllib.loads(pyproject.read_text())["project"]["dependencies"]
    pattern = r"pydantic-ai-slim(?:\[[^\]]*\])?>=([\d.]+)"
    (floor,) = [found[1] for entry in dependencies if (found := re.match(pattern, entry))]
    installed = version("pydantic-ai-slim")
    print(f"pydantic-ai-slim {installed}, declared floor {floor}")
    if re.sub(r"(\.0)+$", "", installed) != re.sub(r"(\.0)+$", "", floor):
        sys.exit("FAILED: the installed pydantic-ai-slim is not the declared floor")


async def _model(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
    """Answer each prompt its own way, and in words once a tool has returned."""
    parts = [part for message in messages for part in message.parts]
    prompt = next(part.content for part in parts if isinstance(part, UserPromptPart))
    if prompt == _PLAIN or any(isinstance(part, ToolReturnPart) for part in parts):
        yield "answered"
    elif prompt == _TOOL:
        yield {0: DeltaToolCall(name="double", json_args='{"n": 4}', tool_call_id="c1")}
    else:
        yield {0: DeltaToolCall(name="relay", json_args="{}", tool_call_id="c2")}


def _helper(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    return ModelResponse(parts=[TextPart("helper answer")])


async def _relay(ctx: RunContext[Any]) -> str:
    """Hand a helper agent's real response on to the run."""
    helper = await Agent(FunctionModel(_helper)).run("help")
    after = ModelRequest(parts=[UserPromptPart("after the helper")])
    ctx.enqueue(helper.all_messages()[-1], after)
    return "relayed"


def _mount() -> None:
    # These reach models, so they wait for ``django.setup()``.
    from django.contrib.auth import get_user_model  # noqa: PLC0415 - needs the app registry
    from django_spec_agents.contrib.store.default_conversation_store import (  # noqa: PLC0415
        DefaultConversationStore,
    )

    call_command("migrate", verbosity=0)
    user = get_user_model().objects.create(username="floor")
    registry = ToolRegistry()

    @tool(registry)
    def double(n: int) -> int:
        """Double a number."""
        return n * 2

    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(_relay, name="relay")
    server = AGUIServer(
        registry,
        model=FunctionModel(stream_function=_model),
        toolsets=[toolset],
        conversation_store=DefaultConversationStore(),
        get_user=lambda _request: user,
        csrf_exempt=True,
    )
    urlpatterns.append(path("agent/", server.urls))


async def _turn(thread_id: str, prompt: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run one turn, and return its stream and the thread as stored."""
    client = AsyncClient()
    body = {
        "threadId": thread_id,
        "runId": f"run-{thread_id}",
        "state": {},
        "messages": [{"id": f"user-{thread_id}", "role": "user", "content": prompt}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    response = await client.post("/agent/", data=json.dumps(body), content_type="application/json")
    assert response.status_code == 200, (response.status_code, response.content)
    stream = b"".join([chunk async for chunk in response.streaming_content]).decode()
    frames = [json.loads(line[6:]) for line in stream.splitlines() if line.startswith("data: ")]
    errors = [frame for frame in frames if frame["type"] == "RUN_ERROR"]
    assert not errors and frames[-1]["type"] == "RUN_FINISHED", errors or frames
    stored = await client.get(f"/agent/threads/{thread_id}/")
    assert stored.status_code == 200, (stored.status_code, stored.content)
    return frames, stored.json()["messages"]


async def _serve() -> None:
    _, stored = await _turn("plain", _PLAIN)
    assert [m["role"] for m in stored] == ["user", "assistant"], stored
    assert stored[-1]["content"] == "answered", stored
    print("SERVED a plain answer")

    _, stored = await _turn("tool", _TOOL)
    assert [m["role"] for m in stored] == ["user", "assistant", "tool", "assistant"], stored
    assert stored[2]["content"] == "8", stored
    print("SERVED a tool call")

    frames, stored = await _turn("delivery", _DELIVERY)
    roles = [m["role"] for m in stored]
    assert roles == ["user", "assistant", "tool", "activity", "assistant"], stored
    (streamed,) = [frame for frame in frames if frame["type"] == "ACTIVITY_SNAPSHOT"]
    assert stored[3]["content"] == streamed["content"], (stored[3], streamed)
    handed_on = [m.get("content") for m in streamed["content"]["messages"]]
    assert handed_on == ["helper answer", "after the helper"], streamed
    print("SERVED an enqueued delivery")


def main() -> None:
    _check_the_floor()
    with tempfile.TemporaryDirectory() as directory:
        database = {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(Path(directory) / "floor.sqlite3"),
        }
        settings.configure(
            SECRET_KEY="x",
            ALLOWED_HOSTS=["testserver"],
            USE_TZ=True,
            ROOT_URLCONF=__name__,
            INSTALLED_APPS=[
                "django.contrib.contenttypes",
                "django.contrib.auth",
                "django_spec_agents.contrib.store",
            ],
            DATABASES={"default": database},
            # So a failed run names its exception in the output of the job.
            DJANGO_AG_UI={"TOOL_FAILURE": {"INCLUDE_DETAIL": True}},
        )
        django.setup()
        _mount()
        asyncio.run(_serve())


if __name__ == "__main__":
    main()
