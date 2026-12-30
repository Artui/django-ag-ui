from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai.messages import ModelMessage
from pydantic_ai.ui import _adapter


def with_revocations(
    history: Sequence[ModelMessage], kept: list[ModelMessage]
) -> list[ModelMessage]:
    """``kept``, with what ``history`` revoked for good: nothing, in a Pydantic AI that cannot."""
    keep = getattr(_adapter, "keep_capability_revocations", None)
    return kept if keep is None else keep(history, kept, index=len(kept), deferred_ids=None)


__all__ = ["with_revocations"]
