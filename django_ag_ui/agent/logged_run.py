from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ag_ui.core import ActivityMessage, Event
from pydantic import TypeAdapter

from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.types.noted_run import NotedRun
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

_EVENT: TypeAdapter[Any] = TypeAdapter(Event)
_STEPS = ("TEXT_MESSAGE_", "TOOL_CALL_", "ACTIVITY_")


def logged_run(run: UnsavedRun, events: Iterable[dict[str, Any]]) -> UnsavedRun:
    transcript = RunTranscript()
    for event in events:
        # The log leaves out empty fields, which other event types require.
        if event["type"].startswith(_STEPS):
            transcript.add(_EVENT.validate_python(event))
    steps = strip_binary_content(
        [
            step
            for step in transcript.streamed()
            if not isinstance(step, ActivityMessage)
            or step.activity_type == ENQUEUED_MESSAGES_ACTIVITY_TYPE
        ]
    )
    noted = NotedRun(run.run_id, run.prompts, tuple(steps))
    return noted if noted.notes else run


__all__ = ["logged_run"]
