from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import uuid4

from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState

from django_ag_ui.agent.utils import can_release, claim_thread, give_back
from django_ag_ui.constants import RUN_LEASE, STOP_CLAIM_PREFIX

_WAIT_SECONDS = 2.0
_POLL_SECONDS = 0.02


@asynccontextmanager
async def hold_for_stop(
    store: RunStore | None, thread_id: str, run_id: str, *, request: HttpRequest
) -> AsyncGenerator[ThreadRunState | None]:
    """Keep other runs off the thread, once ``run_id`` has its end stored; yields its state."""
    if store is None:
        yield None
        return
    held = f"{STOP_CLAIM_PREFIX}{uuid4()}"
    until = time.monotonic() + _WAIT_SECONDS
    while True:
        state = await store.get(thread_id, request=request)
        active = None if state is None else state.active_run_id
        if not can_release(store) or time.monotonic() >= until:
            break
        if active is None:
            claim = await claim_thread(store, thread_id, held, request=request, lease=RUN_LEASE)
            if claim.claimed:
                try:
                    yield state
                finally:
                    await give_back(store, thread_id, held, request=request)
                return
        elif active != run_id and not active.startswith(STOP_CLAIM_PREFIX):
            break
        await asyncio.sleep(_POLL_SECONDS)
    yield state


__all__ = ["hold_for_stop"]
