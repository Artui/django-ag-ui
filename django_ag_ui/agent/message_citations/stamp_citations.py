from __future__ import annotations

from typing import Any

CITATIONS_FIELD = "citations"
"""The ``metadata`` key an assistant message's citations ride under, streamed and stored.

The value is a list of pydantic-ai's ``Citation`` in its JSON form. An anchor's
``start`` and ``end`` count UTF-16 code units into the message's whole
``content``, so a JavaScript client's ``content.slice(start, end)`` is the range.
"""


def stamp_citations(message: Any, citations: list[dict[str, Any]]) -> Any:
    """A copy of ``message`` carrying ``citations`` in its ``metadata``, or itself when none."""
    if not citations:
        return message
    metadata = {**(message.metadata or {}), CITATIONS_FIELD: citations}
    return message.model_copy(update={"metadata": metadata})


__all__ = ["CITATIONS_FIELD", "stamp_citations"]
