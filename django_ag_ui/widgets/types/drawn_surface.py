from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pydantic_ai.messages import ModelMessage


@dataclass(frozen=True)
class DrawnSurface:
    """A surface a run painted: its `operations`, the call that drew it and that run's messages."""

    operations: list[dict[str, Any]]
    call_id: str
    messages: Sequence[ModelMessage]


__all__ = ["DrawnSurface"]
