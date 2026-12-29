from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore

from django_ag_ui.agent.thread_before_run import ThreadBeforeRun

LOGS = pytest.mark.parametrize("copied", [True, False], ids=["its-thread-logged", "an-older-log"])
"""Whether the log of a run holds the thread it began on, as one of an older release does not."""


def without_thread_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    """Log each run as a release from before the log held the thread it began on."""
    real = DefaultRunStore.append

    async def append(
        self: DefaultRunStore, run_id: str, events: Sequence[Any], *, request: Any
    ) -> int | None:
        kept = [event for event in events if not ThreadBeforeRun.is_entry(event)]
        return await real(self, run_id, kept, request=request)

    monkeypatch.setattr(DefaultRunStore, "append", append)


__all__ = ["LOGS", "without_thread_copies"]
