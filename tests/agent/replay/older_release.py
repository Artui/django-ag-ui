from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from django_ag_ui.agent import agent_session


@contextmanager
def older_release() -> Iterator[None]:
    """Store a run as 0.136.0 did: no start of one, no first request, none named in the thread."""

    async def none(self: agent_session.AgentSession) -> None:
        return None

    async def not_kept(self: agent_session.AgentSession, messages: Any) -> bool:
        return False

    with pytest.MonkeyPatch.context() as patch:
        if hasattr(agent_session, "with_saved_run"):
            patch.setattr(agent_session.AgentSession, "_store_start", none)
            patch.setattr(agent_session.AgentSession, "_keep_request", not_kept, raising=False)
            patch.setattr(agent_session, "with_saved_run", lambda messages, mark: messages)
        yield


__all__ = ["older_release"]
