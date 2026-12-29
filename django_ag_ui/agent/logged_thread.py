from __future__ import annotations

from typing import Any

from ag_ui.core import Event
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic import TypeAdapter

from django_ag_ui.agent.logged_start import logged_start
from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.types.logged_thread import LoggedThread

_EVENT: TypeAdapter[Any] = TypeAdapter(Event)
_STEPS = ("TEXT_MESSAGE_", "TOOL_CALL_", "ACTIVITY_", "REASONING_")
_ENDS = frozenset({"RUN_FINISHED", "RUN_ERROR"})


async def logged_thread(
    runs: RunStore,
    run_id: str,
    *,
    has_row: bool,
    saved_by: str | None,
    thread_id: str,
    request: HttpRequest,
) -> LoggedThread | None:
    """What the log of ``run_id`` says the thread held, or ``None`` (a deleted row stays so)."""
    if has_row and saved_by is None:
        return None
    events = [entry.event for entry in await runs.read(run_id, request=request)]
    started = logged_start(events)
    copy = next((event["value"] for event in events if ThreadBeforeRun.is_entry(event)), None)
    if started is None or started.thread_id != thread_id or copy is None:
        return None
    if not has_row and any(event["type"] in _ENDS for event in events):
        return None
    transcript = RunTranscript()
    for event in events:
        if event["type"].startswith(_STEPS):
            transcript.add(_EVENT.validate_python(event))
    if not transcript.streamed():
        return None
    return LoggedThread(
        run_id=run_id,
        before=tuple(copy["messages"]),
        cut=copy["cut"],
        turn=frozenset(message.id for message in started.messages),
        follows_row=saved_by is not None and saved_by == _parent(events),
        transcript=transcript,
    )


def _parent(events: list[dict[str, Any]]) -> str | None:
    start = next(event for event in events if event["type"] == "RUN_STARTED")
    parent = start.get("parentRunId")
    return parent if isinstance(parent, str) else None


__all__ = ["logged_thread"]
