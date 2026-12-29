from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ag_ui.core import Event
from pydantic import TypeAdapter

from django_ag_ui.agent.run_transcript import RunTranscript

_EVENT: TypeAdapter[Any] = TypeAdapter(Event)
_STEPS = ("TEXT_MESSAGE_", "TOOL_CALL_", "ACTIVITY_", "REASONING_")


def logged_steps(events: Iterable[dict[str, Any]]) -> RunTranscript:
    """What the run that logged ``events`` streamed."""
    transcript = RunTranscript()
    for event in events:
        if event["type"].startswith(_STEPS):
            transcript.add(_EVENT.validate_python(event))
    return transcript


__all__ = ["logged_steps"]
