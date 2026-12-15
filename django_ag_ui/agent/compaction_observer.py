from __future__ import annotations

from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from pydantic_ai.capabilities import WrapperCapability
from pydantic_ai.messages import (
    CapabilityLoadDeltaPart,
    CompactionPart,
    ModelMessage,
    SystemPromptPart,
    ToolAvailabilityDeltaPart,
)

# What a compaction writes or carries over by itself, so a message of only these is not counted.
_BOOKKEEPING = (
    CapabilityLoadDeltaPart,
    CompactionPart,
    SystemPromptPart,
    ToolAvailabilityDeltaPart,
)

# The per-run sink a wrapped capability appends to, drained by
# ``inject_compaction_events`` while it forwards the AG-UI stream.
#
# A ``ContextVar`` rather than state on the observer, which is built once at
# configuration time and then serves every request: an instance-level list would
# interleave concurrent runs into each other's transcripts. Context variables are
# per-task, and a run whose stream never set one records nothing.
COMPACTION_SINK: ContextVar[list[Compaction] | None] = ContextVar(
    "django_ag_ui_compaction_sink", default=None
)


@dataclass(frozen=True)
class Compaction:
    """One firing: how many messages it removed, and the run and step ``compact_history`` ran in."""

    before: int
    after: int
    step: tuple[str | None, int] | None = None

    @property
    def removed(self) -> int:
        return self.before - self.after


class CompactionObserver(WrapperCapability[Any]):
    """Wraps a compaction capability and records each time it trims the history."""

    def __init__(self, wrapped: Any) -> None:
        super().__init__(wrapped)

    @property
    def _has_compact_history(self) -> bool:
        """The wrapped answer: core takes the override below for a strategy that can compact."""
        return self.wrapped._has_compact_history

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        before = _counted(request_context.messages)
        result = await super().before_model_request(ctx, request_context)
        _record(Compaction(before=before, after=_counted(result.messages)))
        return result

    async def compact_history(self, ctx: Any, request: Any) -> Any:
        """Never called on pydantic-ai below 2.81, which has no such hook."""
        before = _counted(request.messages)
        result = await super().compact_history(ctx, request)
        if result is not None:
            step = (ctx.run_id, ctx.run_step)
            _record(Compaction(before=before, after=_counted(result.messages), step=step))
        return result


def _counted(messages: Sequence[ModelMessage]) -> int:
    return sum(any(not isinstance(p, _BOOKKEEPING) for p in message.parts) for message in messages)


def _record(compaction: Compaction) -> None:
    """One step keeps its last compaction: core discarded an earlier one, or it was a tier's."""
    sink = COMPACTION_SINK.get()
    if sink is None or compaction.removed <= 0:
        return
    if compaction.step is not None:
        sink[:] = [recorded for recorded in sink if recorded.step != compaction.step]
    sink.append(compaction)


__all__ = ["COMPACTION_SINK", "Compaction", "CompactionObserver"]
