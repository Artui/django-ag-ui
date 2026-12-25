from __future__ import annotations

from typing import Any


async def keeps_runs(steps: Any, *, run_id: str, thread_id: str) -> bool:
    """Whether ``steps`` records this caller's runs: one that keeps no anonymous run drops it."""
    from pydantic_ai_harness.step_persistence import RunRecord  # noqa: PLC0415 - optional dependency

    if await steps.get_run(run_id=run_id) is None:
        await steps.register_run(RunRecord(run_id=run_id, conversation_id=thread_id))
    return await steps.get_run(run_id=run_id) is not None


__all__ = ["keeps_runs"]
