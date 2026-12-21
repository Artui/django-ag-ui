from __future__ import annotations

from contextlib import suppress
from typing import Any

from django_ag_ui.constants import SUBAGENT_STOPPED_OUTPUT


class StoppedTaskOutput:
    """The ``DelegationTasks`` observer that words a task a person stopped, chained before another.

    Its settled notice comes before the parent's read; ``TaskCancelledEvent`` is too early."""

    def __init__(self, observer: Any) -> None:
        self._observer = observer
        self._asked: set[str] = set()

    @classmethod
    def on(cls, owner: Any) -> StoppedTaskOutput | None:
        """The one installed on ``owner`` (shareable between runs), or ``None`` if it cannot be."""
        try:
            if not isinstance(owner.observer, cls):
                owner.observer = cls(owner.observer)
            return owner.observer
        except AttributeError:
            return None

    def asked(self, task_id: str) -> None:
        """Note a person's cancellation request, which the harness does not record as theirs."""
        self._asked.add(task_id)

    async def __call__(self, notice: Any) -> None:
        try:
            self._word(notice.task)
        finally:
            if self._observer is not None:
                await self._observer(notice)

    def _word(self, task: Any) -> None:
        if task.status != "finished":
            return
        stopped = task.outcome == "cancelled" and (task.user_stopped or task.id in self._asked)
        self._asked.discard(task.id)
        if stopped:
            with suppress(AttributeError):
                task.output = SUBAGENT_STOPPED_OUTPUT.format(agent=task.agent_name)


__all__ = ["StoppedTaskOutput"]
