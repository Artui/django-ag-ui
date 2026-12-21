from __future__ import annotations

from typing import Any

from django_ag_ui.constants import SUBAGENT_STOPPED_OUTPUT


class StoppedTaskOutput:
    """The ``DelegationTasks`` observer that words a task a person stopped, chained before another.

    Its settled notice comes before the parent's read; ``TaskCancelledEvent`` is too early."""

    def __init__(self, observer: Any) -> None:
        self._observer = observer
        self._asked: set[str] = set()

    @classmethod
    def on(cls, owner: Any) -> StoppedTaskOutput:
        """The one installed on ``owner``, which an application may share between runs."""
        if not isinstance(owner.observer, cls):
            owner.observer = cls(owner.observer)
        return owner.observer

    def asked(self, task_id: str) -> None:
        """Note a person's cancellation request, which the harness does not record as theirs."""
        self._asked.add(task_id)

    async def __call__(self, notice: Any) -> None:
        task = notice.task
        if task.status == "finished":
            if task.outcome == "cancelled" and (task.user_stopped or task.id in self._asked):
                task.output = SUBAGENT_STOPPED_OUTPUT.format(agent=task.agent_name)
            self._asked.discard(task.id)
        if self._observer is not None:
            await self._observer(notice)


__all__ = ["StoppedTaskOutput"]
