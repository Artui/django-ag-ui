from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.utils import last_message


def split_saved_run(messages: Sequence[Message]) -> tuple[list[Message], str | None]:
    """``messages`` less their saved-run record, and its run while it names the last message."""
    kept: list[Message] = []
    records: list[ActivityMessage] = []
    for message in messages:
        if (
            isinstance(message, ActivityMessage)
            and message.activity_type == SAVED_RUN_ACTIVITY_TYPE
        ):
            records.append(message)
        else:
            kept.append(message)
    last = last_message(kept)
    runs = {
        run
        for record in records
        if last is not None
        and record.content.get("last") == last.id
        and isinstance(run := record.content.get("run"), str)
    }
    return kept, runs.pop() if len(runs) == 1 else None


__all__ = ["split_saved_run"]
