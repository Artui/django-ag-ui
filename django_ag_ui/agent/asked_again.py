from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.types.continued_thread import ContinuedThread


def asked_again(
    thread: ContinuedThread | None, turn: Sequence[Message], *, answers: bool
) -> str | None:
    """The id of the prompt a new ``turn`` cuts the resumed ``thread`` at, or ``None``."""
    if thread is not None and not answers and len(thread.before) < len(thread.resumed):
        return thread.resumed[len(thread.before)].id
    last = turn[-1] if turn else None
    return last.id if isinstance(last, UserMessage) else None


__all__ = ["asked_again"]
