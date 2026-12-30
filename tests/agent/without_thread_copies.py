from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore

from django_ag_ui.agent import agent_session
from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun

LOGS = pytest.mark.parametrize("copied", [True, False], ids=["its-thread-logged", "an-older-log"])
"""Whether the log of a run holds the thread it began on, as one of an older release does not."""


def without_thread_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as a release that logs no thread of a run, saves none at its start and marks none."""
    real = DefaultRunStore.append

    async def append(
        self: DefaultRunStore, run_id: str, events: Sequence[Any], *, request: Any
    ) -> int | None:
        kept = [event for event in events if not ThreadBeforeRun.is_entry(event)]
        return await real(self, run_id, kept, request=request)

    async def none(self: AgentSession) -> None:
        return None

    monkeypatch.setattr(DefaultRunStore, "append", append)
    monkeypatch.setattr(AgentSession, "_store_start", none)
    monkeypatch.setattr(agent_session, "with_saved_run", lambda messages, mark: messages)


__all__ = ["LOGS", "without_thread_copies"]
