from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable
from typing import Any

from ag_ui.core import RunAgentInput
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic_ai.messages import ToolCallPart

from django_ag_ui.agent.approved_calls import approved_calls
from django_ag_ui.agent.edited_arguments import edited_arguments


async def logged_calls(
    runs: RunStore, run_id: str, calls: Collection[str], *, thread_id: str, request: HttpRequest
) -> list[ToolCallPart]:
    """``calls`` as streamed then edited, newest last; a client can name any run as a parent."""
    held: list[ToolCallPart] = []
    edits: list[tuple[str, dict[str, Any]]] = []
    at: str | None = run_id
    wanted, read = set(calls), set[str]()
    while wanted and at is not None and at not in read:
        read.add(at)
        events = [entry.event for entry in await runs.read(at, request=request)]
        started = _started_with(events)
        if at != run_id and (started is None or started.thread_id != thread_id):
            break
        streamed = _streamed(events)
        held += [streamed[call] for call in streamed if call in wanted]
        if started is None:
            break
        wanted = (wanted - streamed.keys()) & approved_calls(started)
        edited = edited_arguments(started.resume or ())
        edits += [(call, edited[call]) for call in edited if call in wanted]
        at = started.parent_run_id
    names = {call.tool_call_id: call.tool_name for call in held}
    return held + [ToolCallPart(names[c], args, c) for c, args in reversed(edits) if c in names]


def _streamed(events: Iterable[dict[str, Any]]) -> dict[str, ToolCallPart]:
    names: dict[str, str] = {}
    args: defaultdict[str, str] = defaultdict(str)
    for event in events:
        if event["type"] == "TOOL_CALL_START":
            names[event["toolCallId"]] = event["toolCallName"]
            args.pop(event["toolCallId"], None)
        elif event["type"] == "TOOL_CALL_ARGS":
            args[event["toolCallId"]] += event["delta"]
    return {call: ToolCallPart(name, args[call], call) for call, name in names.items()}


def _started_with(events: Iterable[dict[str, Any]]) -> RunAgentInput | None:
    """The input the run logged at its start, which leaves out the fields that were empty."""
    kept = (e["input"] for e in events if e["type"] == "RUN_STARTED" and "input" in e)
    start = next(kept, None)
    if start is None:
        return None
    return RunAgentInput.model_validate({"state": None, "forwardedProps": None, **start})


__all__ = ["logged_calls"]
