from __future__ import annotations

from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from typing import Any

from ag_ui.core import ActivitySnapshotEvent
from pydantic import ValidationError
from pydantic_ai.messages import CompactionPart, ModelMessage, ToolReturnPart

from django_ag_ui.constants import A2UI_ACTIVITY_TYPE, A2UI_SURFACE_ID_PREFIX
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface


async def find_drawn_surfaces(
    store: Any, thread_id: str, call_ids: Iterable[str]
) -> dict[str, DrawnSurface]:
    """Each call's surface, from the newest run that made it here or before the thread's fork."""
    wanted = set(call_ids)
    runs = await store.list_runs(conversation_id=thread_id) if wanted else []
    snapshots: dict[str, Sequence[ModelMessage]] = {}
    found = await _drawn_by(store, runs, wanted, snapshots)
    wanted -= found.keys()
    if not wanted or not runs or runs[0].parent_run_id is None:
        return found
    wanted = _held(await _messages_of(store, runs[0].run_id, snapshots), wanted)
    seen = {run.run_id for run in runs}
    while wanted and (runs := await _runs_before_fork(store, runs[0].parent_run_id, seen)):
        seen |= {run.run_id for run in runs}
        drawn = await _drawn_by(store, runs, wanted, snapshots)
        found |= drawn
        wanted -= drawn.keys()
    return found


async def _drawn_by(
    store: Any,
    runs: Sequence[Any],
    call_ids: AbstractSet[str],
    snapshots: dict[str, Sequence[ModelMessage]],
) -> dict[str, DrawnSurface]:
    """The surfaces ``runs`` drew, each from the newest that made the call: its times are true."""
    found: dict[str, DrawnSurface] = {}
    wanted = set(call_ids)
    for run in reversed(runs):
        if not wanted:
            break
        made = wanted & {event.tool_call_id for event in await store.list_events(run_id=run.run_id)}
        if not made:
            continue
        messages = await _messages_of(store, run.run_id, snapshots)
        for part in (part for message in messages for part in message.parts):
            if isinstance(part, ToolReturnPart) and part.tool_call_id in made:
                operations = _painted(part.metadata, part.tool_call_id)
                if operations is not None:
                    found[part.tool_call_id] = DrawnSurface(operations, part.tool_call_id, messages)
        wanted -= found.keys()
    return found


def _held(messages: Sequence[ModelMessage], call_ids: set[str]) -> set[str]:
    """The calls a fork's history may hold: any of them once a compaction has shortened it."""
    parts = [part for message in messages for part in message.parts]
    if any(isinstance(part, CompactionPart) for part in parts):
        return call_ids
    return call_ids & {part.tool_call_id for part in parts if isinstance(part, ToolReturnPart)}


async def _runs_before_fork(store: Any, run_id: str | None, seen: AbstractSet[str]) -> list[Any]:
    """The forked run and its thread's earlier ones; none if it is gone or already read."""
    if run_id is None or run_id in seen:
        return []
    forked = await store.get_run(run_id=run_id)
    if forked is None:
        return []
    if forked.conversation_id is None:
        return [forked]
    runs = await store.list_runs(conversation_id=forked.conversation_id)
    return [run for run in runs if run.started_at <= forked.started_at and run.run_id not in seen]


async def _messages_of(
    store: Any, run_id: str, snapshots: dict[str, Sequence[ModelMessage]]
) -> Sequence[ModelMessage]:
    """What the run's last snapshot holds, an interrupted one included, read from the store once."""
    if run_id not in snapshots:
        snapshot = await store.latest_snapshot(run_id=run_id, include_interrupted=True)
        snapshots[run_id] = [] if snapshot is None else snapshot.messages
    return snapshots[run_id]


def _painted(metadata: Any, call_id: str) -> list[dict[str, Any]] | None:
    """The operations of the activity a return carries: an event, or its stored fields."""
    message_id = f"{A2UI_SURFACE_ID_PREFIX}{call_id}"
    for entry in metadata if isinstance(metadata, list) else [metadata]:
        try:
            event = ActivitySnapshotEvent.model_validate(entry)
        except ValidationError:
            continue
        if event.activity_type == A2UI_ACTIVITY_TYPE and event.message_id == message_id:
            return event.content["a2ui_operations"]
    return None


__all__ = ["find_drawn_surfaces"]
