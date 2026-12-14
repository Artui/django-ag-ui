from __future__ import annotations

import json
import pathlib
from typing import Any

from django.test import override_settings
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_agui_view import _drain, _post, _registry

FIXTURE = (
    pathlib.Path(__file__).parent.parent / "fixtures" / "a2ui_web_component_catalog_0_41_0.json"
)
ENTRY: dict[str, str] = json.loads(FIXTURE.read_text())
ENABLED = override_settings(DJANGO_AG_UI={"A2UI": {"ENABLED": True}})
TRUNCATED = "[truncated: client context is capped at"


def _body() -> bytes:
    context = [{"description": ENTRY["description"], "value": ENTRY["value"]}]
    return json.dumps(
        {
            "threadId": "t1",
            "runId": "r1",
            "state": {},
            "messages": [{"id": "u1", "role": "user", "content": "show it"}],
            "tools": [],
            "context": context,
            "forwardedProps": {},
        }
    ).encode()


async def _seen_by_the_model() -> tuple[str, list[str]]:
    instructions: list[str | None] = []
    offered: list[str] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        instructions.append(info.instructions)
        offered.extend(tool.name for tool in info.function_tools)
        yield "done"

    view = DjangoAGUIView(_registry(), model=FunctionModel(stream_function=stream))
    await _drain(await view(_post(_body())))
    (seen,) = instructions
    assert seen is not None
    return seen, offered


@ENABLED
async def test_the_web_components_basic_catalog_reaches_the_model_whole_at_the_default_cap() -> (
    None
):
    seen, offered = await _seen_by_the_model()

    assert len(ENTRY["value"]) == 12143
    assert ENTRY["value"] in seen
    assert TRUNCATED not in seen
    assert "render_a2ui" in offered


@ENABLED
@override_settings(
    DJANGO_AG_UI={"A2UI": {"ENABLED": True}, "RUN_CONTEXT": {"MAX_CHARS": len(ENTRY["value"]) - 1}}
)
async def test_one_character_under_the_catalog_the_model_is_told_it_was_cut() -> None:
    seen, _offered = await _seen_by_the_model()

    assert ENTRY["value"] not in seen
    assert f"{TRUNCATED} {len(ENTRY['value']) - 1} characters]" in seen
