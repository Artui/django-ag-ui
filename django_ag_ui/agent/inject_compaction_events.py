from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator

from ag_ui.core import ActivitySnapshotEvent, BaseEvent

from django_ag_ui.agent.compaction_observer import COMPACTION_SINK
from django_ag_ui.agent.types.compaction import Compaction

COMPACTION_ACTIVITY_TYPE = "compaction"
"""``activity_type`` clients match on to render the indicator."""


async def inject_compaction_events(stream: AsyncIterator[BaseEvent]) -> AsyncIterator[BaseEvent]:
    """Forward ``stream``, interleaving an activity event per recorded compaction."""
    sink: list[Compaction] = []
    token = COMPACTION_SINK.set(sink)
    try:
        async for event in stream:
            for compaction in _drain(sink):
                yield compaction
            yield event
        for compaction in _drain(sink):
            yield compaction
    finally:
        with contextlib.suppress(ValueError):
            COMPACTION_SINK.reset(token)


def _drain(sink: list[Compaction]) -> list[BaseEvent]:
    """Take everything recorded so far, leaving the sink empty."""
    recorded, sink[:] = list(sink), []
    return [_to_event(compaction) for compaction in recorded]


def _to_event(compaction: Compaction) -> BaseEvent:
    return ActivitySnapshotEvent(
        message_id=f"compaction-{uuid.uuid4()}",
        activity_type=COMPACTION_ACTIVITY_TYPE,
        content={
            "removed": compaction.removed,
            "before": compaction.before,
            "after": compaction.after,
        },
    )


__all__ = ["COMPACTION_ACTIVITY_TYPE", "inject_compaction_events"]
