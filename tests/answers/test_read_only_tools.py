from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.models.test import TestModel
from pydantic_ai.tools import DeferredToolRequests, ToolDefinition, ToolDenied
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.answers.read_only_tools import DEFERRED, ReadOnlyTools


def _defs(**metadata_by_name: Any) -> list[ToolDefinition]:
    return [ToolDefinition(name=name, metadata=meta) for name, meta in metadata_by_name.items()]


async def _kept(capability: ReadOnlyTools, tool_defs: list[ToolDefinition]) -> list[str]:
    ctx: Any = None
    return [t.name for t in await capability.prepare_tools(ctx, tool_defs)]


async def test_spec_selector_kept_and_service_spec_dropped() -> None:
    tool_defs = _defs(
        list_entries={"annotations": {"readOnlyHint": True}},
        create_entry={"annotations": {"readOnlyHint": False}},
    )
    assert await _kept(ReadOnlyTools(), tool_defs) == ["list_entries"]


async def test_plain_tool_without_destructive_mark_dropped_unless_allowlisted() -> None:
    tool_defs = _defs(write_week_note=None, other_note=None)
    assert await _kept(ReadOnlyTools(), tool_defs) == []
    assert await _kept(ReadOnlyTools(["write_week_note"]), tool_defs) == ["write_week_note"]


@pytest.mark.parametrize(
    "metadata", [None, {}, {"annotations": None}, {"annotations": {}}, {"annotations": "yes"}]
)
async def test_tool_without_usable_annotations_dropped(metadata: Any) -> None:
    assert await _kept(ReadOnlyTools(), _defs(bridged=metadata)) == []


async def test_only_literal_true_hint_counts() -> None:
    tool_defs = _defs(truthy={"annotations": {"readOnlyHint": 1}})
    assert await _kept(ReadOnlyTools(), tool_defs) == []


async def test_filter_applies_inside_an_agent_run() -> None:
    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(
        lambda: "a", name="reader", metadata={"annotations": {"readOnlyHint": True}}
    )
    toolset.add_function(lambda: "b", name="writer")
    model = TestModel(call_tools="all")
    agent = Agent(model, toolsets=[toolset], capabilities=[ReadOnlyTools()])
    await agent.run("go")
    assert [t.name for t in model.last_model_request_parameters.function_tools] == ["reader"]


async def test_every_approval_is_denied_and_every_external_call_is_refused() -> None:
    asked = ToolCallPart("purge", {}, tool_call_id="a")
    external = ToolCallPart("client", {}, tool_call_id="c")
    ctx: Any = None
    requests = DeferredToolRequests(calls=[external], approvals=[asked])

    results = await ReadOnlyTools().handle_deferred_tool_calls(ctx, requests=requests)

    assert results is not None
    assert list(results.approvals) == ["a"]
    assert isinstance(results.approvals["a"], ToolDenied)
    assert results.calls == {"c": DEFERRED}
