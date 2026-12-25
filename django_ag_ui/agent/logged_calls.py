from __future__ import annotations

from collections import defaultdict

from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic_ai.messages import ToolCallPart


async def logged_calls(runs: RunStore, run_id: str, *, request: HttpRequest) -> list[ToolCallPart]:
    """The tool calls ``run_id`` streamed, read from its log in the run store."""
    names: dict[str, str] = {}
    args: defaultdict[str, str] = defaultdict(str)
    for entry in await runs.read(run_id, request=request):
        if entry.event["type"] == "TOOL_CALL_START":
            names[entry.event["toolCallId"]] = entry.event["toolCallName"]
            args.pop(entry.event["toolCallId"], None)
        elif entry.event["type"] == "TOOL_CALL_ARGS":
            args[entry.event["toolCallId"]] += entry.event["delta"]
    return [ToolCallPart(name, args[call], call) for call, name in names.items()]


__all__ = ["logged_calls"]
