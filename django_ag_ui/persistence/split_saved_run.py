from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.host_changes import host_changes
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import last_message


def split_saved_run(messages: Sequence[Message]) -> tuple[list[Message], SavedRunMark | None]:
    """``messages`` less their record of the run that stored them, and that record."""
    kept: list[Message] = []
    marks: list[SavedRunMark | None] = []
    for message in messages:
        if (
            isinstance(message, ActivityMessage)
            and message.activity_type == SAVED_RUN_ACTIVITY_TYPE
        ):
            marks.append(SavedRunMark.of(message.content))
        else:
            kept.append(message)
    mark = marks[-1] if marks else None
    if mark is None or any(one is None or one.run_id != mark.run_id for one in marks):
        return kept, None
    last = last_message(kept)
    changed = host_changes(mark.said, mark.changed, kept)
    return kept, replace(
        mark.on(None if last is None else last.id), said=(), changed=tuple(changed)
    )


__all__ = ["split_saved_run"]
