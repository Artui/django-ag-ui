from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from django_ag_ui.constants import MAX_RUN_MENTIONS
from django_ag_ui.mentions.types.mention_ref import MentionRef

_REFS_KEY = "mentions"


def posted_mentions(messages: Sequence[Any]) -> tuple[MentionRef, ...]:
    """What the user messages mention, newest message first and each thing once, up to the limit."""
    found: dict[tuple[str, str], MentionRef] = {}
    for message in reversed(messages):
        for entry in _entries(message):
            ref = _parsed(entry)
            if ref is not None:
                found.setdefault((ref.kind, ref.id), ref)
            if len(found) == MAX_RUN_MENTIONS:
                return tuple(found.values())
    return tuple(found.values())


def _entries(message: Any) -> list[Any]:
    """The raw references one message carries, none unless it is a user's."""
    metadata = getattr(message, "metadata", None)
    if getattr(message, "role", None) != "user" or not isinstance(metadata, Mapping):
        return []
    entries = metadata.get(_REFS_KEY)
    return entries if isinstance(entries, list) else []


def _parsed(entry: Any) -> MentionRef | None:
    """One reference, or ``None`` when a field the contract requires is missing or unusable."""
    if not isinstance(entry, Mapping):
        return None
    named = {key: entry.get(key) for key in ("id", "kind", "label", "text")}
    if not all(isinstance(value, str) for value in named.values()):
        return None
    if not all(named[key].strip() for key in ("id", "kind", "text")):
        return None
    return MentionRef(**named)


__all__ = ["posted_mentions"]
