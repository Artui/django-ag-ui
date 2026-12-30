from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message


def last_start(thread: Sequence[Message], starts: Collection[str], at: int) -> int:
    """The place of the last of ``starts`` up to ``at`` in ``thread``, or its beginning."""
    return max((n for n, m in enumerate(thread[: at + 1]) if m.id in starts), default=0)


__all__ = ["last_start"]
