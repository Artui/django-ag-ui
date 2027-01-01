from __future__ import annotations

import asyncio
import logging
from collections.abc import Collection
from typing import cast

from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.settling_run_store import SettlingRunStore

_logger = logging.getLogger(__name__)

# A page is told that a run finished before the run store is: about a second in all.
_PAUSES = (0.05, 0.1, 0.2, 0.6)


async def settle_stop(
    runs: RunStore | None,
    thread_id: str,
    run_id: str,
    tool_call_ids: Collection[str],
    *,
    request: HttpRequest,
) -> None:
    """Have ``runs`` wait no more on calls whose results are stored; a failure is only logged."""
    if not tool_call_ids or not callable(getattr(runs, "settle_waiting", None)):
        return
    store = cast("SettlingRunStore", runs)
    try:
        for pause in (*_PAUSES, None):
            if await store.settle_waiting(thread_id, run_id, tool_call_ids, request=request):
                return
            state = await store.get(thread_id, request=request)
            if pause is None or state is None or state.active_run_id != run_id:
                return
            await asyncio.sleep(pause)
    except Exception as error:
        _logger.error(
            "django-ag-ui: a stopped run's calls are still listed as waiting (%s)",
            type(error).__name__,
        )


__all__ = ["settle_stop"]
