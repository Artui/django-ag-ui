from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Step:
    """One run of a sequence: what the client posts, and what the model and the worker do."""

    run_id: str
    source: str | None
    kind: str
    posted: list[dict[str, Any]]
    # Posts the client's whole thread ahead of ``posted``.
    whole: bool
    # One entry a request: a tool's name, ``paint``, ``think``, ``FAIL``, ``BREAK`` or the answer.
    script: list[str]
    killed: bool


__all__ = ["Step"]
