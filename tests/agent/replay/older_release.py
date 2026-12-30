from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from django_ag_ui.agent import agent_session


@contextmanager
def older_release() -> Iterator[None]:
    """Store a run as 0.136.0 did, which saved no start of one and named none in the thread."""

    async def none(self: agent_session.AgentSession) -> None:
        return None

    with pytest.MonkeyPatch.context() as patch:
        if hasattr(agent_session, "with_saved_run"):
            patch.setattr(agent_session.AgentSession, "_store_start", none)
            patch.setattr(agent_session, "with_saved_run", lambda messages, mark: messages)
        yield


__all__ = ["older_release"]
