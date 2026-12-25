from __future__ import annotations

from collections.abc import Iterable, Sequence

from ag_ui.core import Message

from django_ag_ui.agent.types.noted_run import NotedRun
from django_ag_ui.agent.with_deliveries import with_deliveries


def with_logged_notes(
    messages: Sequence[Message], runs: Iterable[NotedRun], row: Iterable[Message]
) -> list[Message]:
    """``messages`` with each delivery as its activity, as the log of ``runs`` holds it."""
    held = {message.id for message in row}
    logged = {note.id: note for run in runs for note in run.notes if note.id not in held}
    return [logged.get(message.id, message) for message in with_deliveries(messages)]


__all__ = ["with_logged_notes"]
