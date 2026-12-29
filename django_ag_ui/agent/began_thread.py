from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.utils import messages_from_jsonable


def began_thread(
    copy: dict[str, Any], sent: Sequence[Message], posted: Sequence[Message] = ()
) -> tuple[Message, ...]:
    """The log's copy with the files stored or sent; one without is blank if edited, else out."""
    files = {}
    for m in sent:
        if isinstance(m, UserMessage):
            digest = ThreadBeforeRun.entry([m])["value"]["cut"].get(m.id)
            if digest and digest == copy["cut"].get(m.id):
                files[m.id] = m
    named = {m.id: m for m in messages_from_jsonable([m for m in copy["messages"] if "role" in m])}
    edits = {m.id: UserMessage(id=m.id, content="") for m in posted if isinstance(m, UserMessage)}
    found = {**edits, **named, **files}
    out = [found.get(m["id"]) for m in copy["messages"]]
    kept = [m for m in out if m is not None and m.subagent_run_id is None]
    return tuple(split_saved_run(kept)[0])


__all__ = ["began_thread"]
