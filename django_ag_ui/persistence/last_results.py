from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import AssistantMessage, Message, ToolMessage, UserMessage


def last_results(thread: Sequence[Message]) -> list[ToolMessage]:
    """The results ``thread`` ends on: those after its last prompt or answer."""
    said = (at for at, m in enumerate(thread, 1) if isinstance(m, UserMessage | AssistantMessage))
    return [m for m in thread[max(said, default=0) :] if isinstance(m, ToolMessage)]


__all__ = ["last_results"]
