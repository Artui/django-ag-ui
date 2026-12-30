from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import ActivityMessage, Message, UserMessage


def without_lone_answers(stored: Sequence[Message], posted: Sequence[Message]) -> list[Message]:
    """``stored`` without the answers it opens with that have no prompt and ``posted`` lacks."""
    held = {message.id for message in posted}
    known = (at for at, m in enumerate(stored) if isinstance(m, UserMessage) or m.id in held)
    start = next(known, len(stored))
    lone = any(not isinstance(message, ActivityMessage) for message in stored[:start])
    return [*stored[start if lone else 0 :]]


__all__ = ["without_lone_answers"]
