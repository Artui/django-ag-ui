from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import ActivityMessage, DeveloperMessage, Message, SystemMessage

from django_ag_ui.agent.last_start import last_start
from django_ag_ui.persistence.message_digest import message_digest


def shown_from(
    stored: Sequence[Message], posted: Sequence[Message], starts: Collection[str]
) -> int:
    """Where the turns that ``posted`` stands for begin in ``stored``: its end if it shows none."""
    said = [m for m in posted if not isinstance(m, _ASIDE) and m.subagent_run_id is None]
    held = {(m.role, m.id) for m in said}
    at = next((n for n, m in enumerate(stored) if (m.role, m.id) in held), None)
    if at is None:
        at = _reads_from(stored, said)
    return len(stored) if at is None else last_start(stored, starts, at)


# A client may send these with every post, so they do not say which turns it shows.
_ASIDE = (ActivityMessage, SystemMessage, DeveloperMessage)


def _reads_from(stored: Sequence[Message], said: Sequence[Message]) -> int | None:
    """Where ``stored`` reads as ``said`` opens, to its first answer: a client may name anew."""
    told = [digest for m in said if (digest := message_digest(m)) is not None]
    end = next((n for n, digest in enumerate(told, 1) if digest.startswith("a")), None)
    if end is None:
        return None
    row = [(n, digest) for n, m in enumerate(stored) if (digest := message_digest(m)) is not None]
    texts = [digest for _, digest in row]
    return next((at for n, (at, _) in enumerate(row) if texts[n : n + end] == told[:end]), None)


__all__ = ["shown_from"]
