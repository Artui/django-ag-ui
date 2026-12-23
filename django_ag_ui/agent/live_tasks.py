from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection, Coroutine, Mapping
from contextvars import ContextVar
from typing import Any, TypeVar

import anyio
from ag_ui.core import BaseEvent

from django_ag_ui.agent.stopped_task_output import StoppedTaskOutput
from django_ag_ui.agent.subagent_progress import subagent_progress
from django_ag_ui.agent.task_control_refused import TaskControlRefused
from django_ag_ui.agent.task_text import task_text
from django_ag_ui.agent.types.subagent_delegation import SubAgentDelegation

_T = TypeVar("_T")

_CANCELLED = "cancellation requested by you"


class LiveTasks:
    """One live run's sub-agent task control, handed over by its observer, driven by a route.

    Every control runs on the run's own loop: the harness's question futures belong to it."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self._owner: Any = None
        self._sink: asyncio.Queue[BaseEvent] = asyncio.Queue()
        self._cards: Mapping[str, SubAgentDelegation] = {}
        self._remote: frozenset[str] = frozenset()
        self._calls: dict[
            str, list[tuple[SubAgentDelegation, anyio.CancelScope, asyncio.Queue[BaseEvent]]]
        ] = {}

    def open(
        self,
        delegation: SubAgentDelegation,
        scope: anyio.CancelScope,
        sink: asyncio.Queue[BaseEvent],
    ) -> None:
        """Let a stop reach a plain delegation, whose delegate call runs inside ``scope``."""
        self._calls.setdefault(delegation.delegation_id, []).append((delegation, scope, sink))

    def close(self, delegation: SubAgentDelegation, scope: anyio.CancelScope) -> None:
        """Forget the plain delegation that ran in ``scope``: its delegate call is over."""
        calls = self._calls.get(delegation.delegation_id, [])
        calls[:] = [call for call in calls if call[1] is not scope]
        if not calls:
            self._calls.pop(delegation.delegation_id, None)

    def attach(
        self,
        owner: Any,
        *,
        sink: asyncio.Queue[BaseEvent],
        cards: Mapping[str, SubAgentDelegation],
        remote: Collection[str],
    ) -> None:
        """Keep the run's ``DelegationTasks``, its sink and cards; first wins, remote adds."""
        if self._owner is None:
            self._owner, self._sink, self._cards = owner, sink, cards
            StoppedTaskOutput.on(owner)
        if owner is self._owner:
            self._remote |= frozenset(remote)

    def reaches(self, task_id: str) -> bool:
        """Whether a stop would reach the task: it runs, and not on a remote worker."""
        record = self._running(task_id)
        return record is not None and record.agent_name not in self._remote

    def _running(self, task_id: str) -> Any:
        record = None if self._owner is None else self._owner.records.get(task_id)
        return record if record is not None and record.status == "running" else None

    async def tasks(self) -> list[dict[str, Any]]:
        """Every carded task still running, with the question it waits on, if any."""
        return await self._on_loop(self._tasks)

    async def steer(self, task_id: str, message: str) -> None:
        """Send the running task ``message``, read at its next model request."""
        await self._on_loop(lambda: self._steer(task_id, message))

    async def answer(self, task_id: str, question_id: str, answer: str) -> None:
        """Answer the question ``question_id`` the task waits on."""
        await self._on_loop(lambda: self._answer(task_id, question_id, answer))

    async def cancel(self, task_id: str, *, force: bool) -> None:
        """Stop the task before its next model request, or at once with ``force``."""
        await self._on_loop(lambda: self._cancel(task_id, force))

    async def stop(self, delegation_id: str) -> None:
        """Stop the running delegation at once, whether it is a plain one or a task."""
        await self._on_loop(lambda: self._stop(delegation_id))

    async def _tasks(self) -> list[dict[str, Any]]:
        listed = []
        for task_id in list(self._cards):
            try:
                record, delegation = self._card(task_id)
            except TaskControlRefused:
                continue
            pending = self._owner.pending_question(task_id)
            question = None
            if pending is not None:
                question = {"question_id": pending[0], **task_text("question", pending[1])}
            listed.append(
                {
                    "task_id": task_id,
                    "delegation_id": delegation.delegation_id,
                    "agent": delegation.agent,
                    "status": record.status,
                    "background": record.background,
                    "question": question,
                }
            )
        return listed

    async def _steer(self, task_id: str, message: str) -> None:
        delegation = self._card(task_id)[1]
        self._owner.steer(task_id, message)
        self._report(delegation, task_id, "steered", "steered by you", message=message)

    async def _answer(self, task_id: str, question_id: str, answer: str) -> None:
        delegation = self._card(task_id)[1]
        pending = self._owner.pending_question(task_id)
        if (
            pending is None
            or pending[0] != question_id
            or not self._owner.answer(task_id, question_id=question_id, answer=answer)
        ):
            raise TaskControlRefused(409, "not_waiting", "the task is not waiting on that question")
        self._report(
            delegation,
            task_id,
            "answered",
            "answered by you",
            questionId=question_id,
            answer=answer,
        )

    async def _cancel(self, task_id: str, force: bool) -> None:
        record, delegation = self._card(task_id)
        if force:
            await self._force(record, delegation, task_id)
        else:
            self._report(delegation, task_id, "cancel_requested", _CANCELLED, forced=False)
            if (words := StoppedTaskOutput.on(self._owner)) is not None:
                words.asked(task_id)
            self._owner.request_stop(task_id)

    async def _stop(self, delegation_id: str) -> None:
        if calls := self._calls.get(delegation_id):
            stoppable = [call for call in calls if not call[1].cancel_called]
            if not stoppable:
                raise _stopping()
            delegation, scope, sink = stoppable[0]
            sink.put_nowait(_stop_requested(delegation))
            scope.cancel()
            return
        for task_id, delegation in self._cards.items():
            record = self._running(task_id)
            if delegation.delegation_id == delegation_id and record is not None:
                if record.agent_name in self._remote:
                    raise _remote()
                if record.user_stopped:
                    raise _stopping()
                return await self._force(record, delegation, task_id)
        raise TaskControlRefused(
            404, "no_delegation", "the run has no running delegation by that id"
        )

    async def _force(self, record: Any, delegation: SubAgentDelegation, task_id: str) -> None:
        self._report(delegation, task_id, "cancel_requested", _CANCELLED, forced=True)
        if not record.user_stopped:
            self._sink.put_nowait(_stop_requested(delegation))
        await self._owner.cancel(task_id, user=True)

    def _card(self, task_id: str) -> tuple[Any, SubAgentDelegation]:
        """The task's record and card, or the refusal a route answers with."""
        record = None if self._owner is None else self._owner.records.get(task_id)
        delegation = self._cards.get(task_id)
        if record is None or record.parent_id is not None:
            raise TaskControlRefused(404, "no_task", "the run has no task by that id")
        if record.status != "running":
            raise TaskControlRefused(409, "not_running", "the task is not running")
        if delegation is None:
            raise TaskControlRefused(404, "no_task", "the run has no task by that id")
        if record.agent_name in self._remote:
            raise _remote()
        return record, delegation

    def _report(
        self, delegation: SubAgentDelegation, task_id: str, phase: Any, said: str, **task: Any
    ) -> None:
        step = subagent_progress(
            delegation_id=delegation.delegation_id,
            agent=delegation.agent,
            phase=phase,
            status=f"{delegation.agent}: {said}",
            task={"taskId": task_id, **task, "source": "user"},
        )
        self._sink.put_nowait(step)

    async def _on_loop(self, control: Callable[[], Coroutine[Any, Any, _T]]) -> _T:
        """``control`` awaited on the run's loop, from whichever loop the route runs on."""
        if asyncio.get_running_loop() is self.loop:
            return await control()
        work = control()
        try:
            future = asyncio.run_coroutine_threadsafe(work, self.loop)
        except RuntimeError:
            work.close()
            raise TaskControlRefused(404, "not_live_here", "the run has ended") from None
        return await asyncio.wrap_future(future)


def _stop_requested(delegation: SubAgentDelegation) -> BaseEvent:
    return subagent_progress(
        delegation_id=delegation.delegation_id,
        agent=delegation.agent,
        phase="stop_requested",
        status=f"{delegation.agent}: stop requested by you",
        source="user",
    )


def _remote() -> TaskControlRefused:
    return TaskControlRefused(409, "remote", "the task runs on a remote worker")


def _stopping() -> TaskControlRefused:
    return TaskControlRefused(409, "stopping", "the delegation is already stopping")


RUN_TASKS: ContextVar[LiveTasks | None] = ContextVar("django_ag_ui_run_tasks", default=None)


__all__ = ["RUN_TASKS", "LiveTasks"]
