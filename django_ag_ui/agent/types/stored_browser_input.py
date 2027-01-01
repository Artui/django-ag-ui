from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class StoredBrowserInput:
    """A queued browser start's input, the run it resumes, and the approvals it answers.

    ``thread_stored`` says that the caller's thread was stored when the run was enqueued."""

    body: dict[str, Any]
    resume_from: str | None
    resume_parked: bool = False
    asked_by: str | None = None
    asked_calls: tuple[str, ...] = ()
    thread_stored: bool = False


__all__ = ["StoredBrowserInput"]
