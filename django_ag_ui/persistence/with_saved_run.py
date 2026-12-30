from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from ag_ui.core import ActivityMessage, Message

from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import last_message


def with_saved_run(messages: Sequence[Message], mark: SavedRunMark) -> list[Message]:
    """``messages`` holding ``mark``, ahead of the last: hosts and clients read the last one."""
    kept, _ = split_saved_run(messages)
    last = last_message(kept)
    if last is None:
        return kept
    said = {m.id: digest for m in kept if (digest := message_digest(m)) is not None}
    changed = tuple(one for one in mark.changed if said.get(one.id) == one.now)
    ids = {message.id for message in kept}
    starts = tuple(dict.fromkeys(one for one in mark.starts if one in ids))
    whole = replace(mark, last=last.id, said=tuple(said.items()), changed=changed, starts=starts)
    record = ActivityMessage(
        id=f"saved-run-{mark.run_id}",
        role="activity",
        activity_type=SAVED_RUN_ACTIVITY_TYPE,
        content=whole.content(),
    )
    at = next(i for i, message in enumerate(kept) if message is last)
    return [*kept[:at], record, *kept[at:]]


__all__ = ["with_saved_run"]
