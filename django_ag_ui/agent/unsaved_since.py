from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.held_by import held_by
from django_ag_ui.agent.is_compacted import is_compacted


def unsaved_since(
    history: Sequence[ModelMessage],
    row: Sequence[Message],
    *,
    unsaved: Collection[str] = (),
    cut: bool = False,
) -> int | None:
    """Where a compacted or ``cut`` ``history`` turns to runs ``unsaved`` or not in ``row``."""
    if not (cut or is_compacted(history)):
        return None
    since = len(history)
    while since and (run_id := history[since - 1].run_id) is not None:
        run = [message for message in history if message.run_id == run_id]
        if run_id not in unsaved and held_by(run, row):
            return since if since < len(history) else None
        while since and history[since - 1].run_id == run_id:
            since -= 1
    return since


__all__ = ["unsaved_since"]
