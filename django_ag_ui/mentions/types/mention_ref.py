from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MentionRef:
    """One reference a user message carries: a claim from the browser, not a fact.

    ``kind`` and ``id`` say what to look up, as the run's user. ``label`` and ``text`` are only
    what the browser wrote, so a ``resolve`` never answers with them.
    """

    id: str
    """The id the message names, unique within ``kind``. Any string may be posted."""

    kind: str
    """The kind the message names, one of the source's own."""

    label: str
    """The label the composer showed."""

    text: str
    """What stands in the message for this mention, such as ``@Ana Silva``."""


__all__ = ["MentionRef"]
