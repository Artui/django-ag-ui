from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal, cast

import anyio
from ag_ui.core import BaseEvent
from django.core.exceptions import ImproperlyConfigured
from pydantic_ai import CapabilityEvent
from pydantic_ai.capabilities import WrapperCapability
from pydantic_ai.messages import (
    INTERRUPTED_TOOL_RETURN_CONTENT,
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ToolCallPart,
    ToolReturnPart,
)

from django_ag_ui.agent.live_tasks import RUN_TASKS
from django_ag_ui.agent.subagent_lifecycle import subagent_lifecycle
from django_ag_ui.agent.subagent_progress import subagent_progress
from django_ag_ui.agent.subagent_tool_calls import subagent_tool_calls
from django_ag_ui.agent.task_text import task_text
from django_ag_ui.agent.types.subagent_delegation import SubAgentDelegation
from django_ag_ui.agent.utils import escaped_cancel
from django_ag_ui.constants import SUBAGENT_STOPPED_OUTPUT

# pydantic-ai names this sentence only from 2.78, above the floor.
_FAILED_TOOL_RETURN_CONTENT = "Tool execution was interrupted by an error."

# The per-run channel the observer announces onto, drained by
# ``inject_subagent_events`` while it forwards the AG-UI stream.
#
# A ``ContextVar`` rather than state on the observer, which is built once at
# configuration time and then serves every request: an instance-level channel
# would interleave concurrent runs into each other's transcripts. Context
# variables are per-task, and a delegation run outside this transport -- from a
# management command, a worker, a test -- finds no channel and announces
# nothing rather than erroring.
#
# An ``asyncio.Queue`` rather than the plain list ``COMPACTION_SINK`` and
# ``INVALIDATION_SINK`` use, and the difference is the whole point of this
# feature. A list is drained by the injector as the *upstream* stream advances,
# and upstream emits nothing at all while a tool executes -- so a list would
# hold every one of a delegation's progress events until the delegation had
# already finished, which is the stall this exists to fix. A queue can be
# awaited, so the injector can race it against the next upstream event.
SUBAGENT_SINK: ContextVar[asyncio.Queue[BaseEvent] | None] = ContextVar(
    "django_ag_ui_subagent_sink", default=None
)


# The delegation currently executing on this task. Set by ``wrap_tool_execute``
# before the child run starts and read by the event-stream handler once it does.
#
# This is the only route from a child event back to the parent's tool call:
# the handler is given the *child's* ``RunContext``, which knows its own fresh
# run id and nothing about the call that spawned it. Setting a context variable
# inside the tool-call coroutine is what carries the correspondence across --
# and because pydantic-ai runs concurrent tool calls in their own tasks, each
# of two parallel delegations writes into its own copy of the context rather
# than over the other's.
_DELEGATION: ContextVar[SubAgentDelegation | None] = ContextVar(
    "django_ag_ui_subagent_delegation", default=None
)

# One check per delegation this call runs inside, true once a person has stopped that one.
_ENCLOSING: ContextVar[tuple[Callable[[], bool], ...]] = ContextVar(
    "django_ag_ui_subagent_enclosing", default=()
)

_TASK_KINDS = ("sub_agents.task_",)

# The tasks a task-controlled run has assigned, by task id, bound beside ``SUBAGENT_SINK``.
# Only ``TaskAssignedEvent`` / ``TaskResumedEvent`` carry the delegate call; the task's later
# events carry its task id alone, so this is how they find the card they belong to. A dict
# shared by reference, so a steer from another tool call's task sees the same entries.
SUBAGENT_TASKS: ContextVar[dict[str, SubAgentDelegation] | None] = ContextVar(
    "django_ag_ui_subagent_tasks", default=None
)


class SubAgentObserver(WrapperCapability[Any]):
    """Wraps a ``SubAgents`` capability and reports each delegation as it happens.

    A delegated child runs to completion inside one ``delegate_task`` tool call,
    and a tool call emits nothing between its arguments and its result. So a
    parent that hands a long task to a sub-agent shows a tool card that simply
    sits there -- for a minute, for five -- with no way to tell a working run
    from a wedged one. Wrapping the capability is the seam for saying so:

        capabilities=[SubAgentObserver(SubAgents(agents=[...], agent_folders=None))]

    Opt-in by construction: passing ``SubAgents`` unwrapped emits nothing, and
    costs nothing.

    What reaches the client rides **three carriers, on purpose**. The delegation's
    own lifetime goes on the protocol's ``SUBAGENT_STARTED`` / ``_FINISHED`` /
    ``_ERROR`` events, built by ``subagent_lifecycle``. Each tool call the child
    makes goes twice: on a ``CUSTOM`` event, whose wire contract is
    [`SUBAGENT_EVENT_NAME`][django_ag_ui.SUBAGENT_EVENT_NAME], and on the
    protocol's ``TOOL_CALL_*`` events tagged with ``subagentRunId``, built by
    ``subagent_tool_calls``. All of them key on the parent's own ``delegate_task``
    tool call id -- as ``parentToolCallId``, as ``delegationId`` and inside the
    ``subagentRunId`` -- so a client augments the card it already drew rather
    than opening a second row beside it.

    The ``CUSTOM`` steps stay beside the tagged events because ``@ag-ui/client``
    materialises the tagged ones into its message list, which a thread restore
    replays: the ``CUSTOM`` step is the one a client can draw as live progress
    without it coming back on reload. ``subagent_progress`` carries the reasoning.

    **With ``SubAgents(task_control=...)`` the task, not the call, is the
    delegation.** A background task's ``delegate_task`` returns a receipt while the
    child keeps running, so closing on the call's return would close a delegation
    whose steps were still to come. Under task control the observer opens on
    ``TaskStartedEvent``, closes on ``TaskCompletedEvent`` / ``TaskFailedEvent`` /
    ``TaskCancelledEvent``, and reports backgrounding, steering, questions,
    answers, cancellation requests and retries as ``CUSTOM`` steps of their own.

    **The observer installs itself onto the capability you hand it.** Reporting
    a child's tool calls needs ``SubAgents.event_stream_handler``, which only the
    capability that starts the child run can pass on, so construction sets that
    field on the wrapped instance. Two consequences worth stating rather than
    discovering: wrapping a ``SubAgents`` that *already* carries a handler is
    refused (silently replacing it would lose whatever it was for), and the
    instance you passed is the one that changed. The second is harmless in a way
    worth knowing -- the installed handler announces onto
    ``SUBAGENT_SINK``, which no run outside this transport's stream ever binds,
    so the same instance reused at an unwrapped endpoint behaves exactly as it
    did before.

    Subclassing ``WrapperCapability`` (pydantic-ai's supported wrapper, analogous
    to ``WrapperToolset``) rather than hand-rolling a proxy keeps the rest of the
    capability protocol intact -- ordering, the ``has_*`` hook-introspection
    flags and every other lifecycle method delegate untouched.
    """

    def __init__(self, wrapped: Any) -> None:
        _install_handler(wrapped, self._forward_child_events)
        super().__init__(wrapped)

    @property
    def _delegate_tool_name(self) -> str:
        """The wrapped capability's delegate-tool name, read on access."""
        return str(cast("Any", self.wrapped).tool_name)

    @property
    def _task_controlled(self) -> bool:
        """Whether the task events, not the delegate call, open and close a delegation."""
        return getattr(self.wrapped, "task_control", None) is not None

    async def wrap_tool_execute(
        self,
        ctx: Any,
        *,
        call: Any,
        tool_def: Any,
        args: dict[str, Any],
        handler: Any,
    ) -> Any:
        """Announce the delegation this call is, then run it.

        This hook fires for **every** tool in the parent run, not only the ones
        the wrapped capability contributed -- pydantic-ai composes one root
        capability and asks it about each call -- so the delegate tool is picked
        out by name and everything else is delegated untouched.

        **Every exit path closes the delegation it opened, cancellation
        included** -- which reverses an earlier choice here, and the reason is
        worth keeping. Not announcing on ``asyncio.CancelledError`` was defended
        as "a cancelled run is a client that has gone away, and there is nobody
        left to tell", and that holds only when the whole *run* was cancelled. A
        single tool call can be cancelled while the run continues, and under the
        protocol's own lifecycle an unclosed delegation is not merely a missing
        line: ``@ag-ui/client`` refuses ``RUN_FINISHED`` while any delegation is
        still open, so the omission would take down the run it was trying not to
        disturb. Announcing into a sink nobody is draining costs nothing, which
        makes the safe direction the cheap one.

        A person's stop is the one cancellation that does not leave this hook: the
        parent gets a sentence saying so as the call's result, and its run goes on.
        """
        if call.tool_name != self._delegate_tool_name:
            return await super().wrap_tool_execute(
                ctx, call=call, tool_def=tool_def, args=args, handler=handler
            )
        delegation = SubAgentDelegation(
            delegation_id=call.tool_call_id,
            agent=str(args.get("agent_name", "")),
        )
        token = _DELEGATION.set(delegation)
        if self._task_controlled:
            self._hand_over()
            try:
                return await super().wrap_tool_execute(
                    ctx, call=call, tool_def=tool_def, args=args, handler=handler
                )
            finally:
                _DELEGATION.reset(token)
        above = (*_ENCLOSING.get(), *_task_above())
        _emit(_lifecycle(delegation, phase="started"))
        result: Any = SUBAGENT_STOPPED_OUTPUT.format(agent=delegation.agent)
        try:
            with _stoppable(delegation) as scope, scope:
                inside = _ENCLOSING.set((*above, lambda: scope.cancel_called))
                try:
                    result = await super().wrap_tool_execute(
                        ctx, call=call, tool_def=tool_def, args=args, handler=handler
                    )
                finally:
                    _ENCLOSING.reset(inside)
        except BaseException as error:
            stopped = isinstance(error, asyncio.CancelledError) and any(
                person_stopped() for person_stopped in above
            )
            _emit(_lifecycle(delegation, phase="cancelled" if stopped else "failed"))
            raise
        else:
            settled = "failed" if _crashed_inside_a_task(result) else "finished"
            closed = "cancelled" if scope.cancelled_caught else settled
            _emit(_lifecycle(delegation, phase=closed))
            return result
        finally:
            _DELEGATION.reset(token)

    def _hand_over(self) -> None:
        """Give the run's live task handle its task owner, sink and cards, for the routes."""
        live, sink, tasks = RUN_TASKS.get(), SUBAGENT_SINK.get(), SUBAGENT_TASKS.get()
        if live is None or sink is None:
            return
        assert tasks is not None
        from pydantic_ai_harness.sub_agents import DelegationTasks  # noqa: PLC0415 - optional dependency

        control = cast("Any", self.wrapped).task_control
        remote = [agent.name for agent in control.remote_agents]
        live.attach(DelegationTasks.current(), sink=sink, cards=tasks, remote=remote)

    async def on_event(self, ctx: Any, *, event: Any) -> None:
        """Report a task-control event, then hand it on to the wrapped capability."""
        if isinstance(event, CapabilityEvent):
            _report_task(event)
        await super().on_event(ctx, event=event)

    async def _forward_child_events(self, ctx: Any, events: AsyncIterable[Any]) -> None:
        """The ``SubAgents.event_stream_handler``: report the child's tool calls."""
        delegation = _DELEGATION.get()
        if delegation is None:
            async for _ in events:
                pass
            return
        unanswered: dict[str, ToolCallPart] = {}
        try:
            async for event in events:
                if isinstance(event, FunctionToolCallEvent):
                    unanswered[event.tool_call_id] = event.part
                    _report_call(delegation, event)
                elif isinstance(event, FunctionToolResultEvent):
                    unanswered.pop(event.tool_call_id, None)
                    ok = event.part.outcome != "retried"
                    _report_result(delegation, event, "returned" if ok else "failed", ok=ok)
        except BaseException as error:
            _close_calls(delegation, unanswered.values(), error)
            raise


def _report_call(delegation: SubAgentDelegation, event: FunctionToolCallEvent) -> None:
    _emit(
        subagent_progress(
            delegation_id=delegation.delegation_id,
            agent=delegation.agent,
            phase="tool_call",
            status=f"{delegation.agent}: calling {event.part.tool_name}",
            tool_call_id=event.tool_call_id,
            tool_name=event.part.tool_name,
        )
    )
    _emit_all(subagent_tool_calls(event, delegation_id=delegation.delegation_id))


def _report_result(
    delegation: SubAgentDelegation,
    event: FunctionToolResultEvent,
    said: str,
    *,
    ok: bool,
    outcome: str | None = None,
) -> None:
    _emit(
        subagent_progress(
            delegation_id=delegation.delegation_id,
            agent=delegation.agent,
            phase="tool_result",
            status=f"{delegation.agent}: {event.part.tool_name} {said}",
            tool_call_id=event.tool_call_id,
            tool_name=event.part.tool_name,
            ok=ok,
        )
    )
    _emit_all(subagent_tool_calls(event, delegation_id=delegation.delegation_id, outcome=outcome))


def _close_calls(
    delegation: SubAgentDelegation, calls: Iterable[ToolCallPart], error: BaseException
) -> None:
    """Answer the calls ``error`` left open, since the child's run reports no result for them."""
    cancelled = isinstance(error, asyncio.CancelledError) and escaped_cancel(error) is None
    outcome: Literal["interrupted", "failed"] = "interrupted" if cancelled else "failed"
    content = INTERRUPTED_TOOL_RETURN_CONTENT if cancelled else _FAILED_TOOL_RETURN_CONTENT
    for call in calls:
        part = ToolReturnPart(call.tool_name, content, call.tool_call_id, outcome=outcome)
        event = FunctionToolResultEvent(part=part)
        _report_result(delegation, event, outcome, ok=False, outcome=outcome)


def _report_task(event: CapabilityEvent) -> None:
    """Announce what one task-control event says about the delegation it belongs to."""
    if not event.kind.startswith(_TASK_KINDS):
        return
    from pydantic_ai_harness.sub_agents import (  # noqa: PLC0415 - optional dependency
        TaskAnsweredEvent,
        TaskBackgroundedEvent,
        TaskCancelledEvent,
        TaskCancelRequestedEvent,
        TaskCompletedEvent,
        TaskFailedEvent,
        TaskForceCancelRequestedEvent,
        TaskQuestionAskedEvent,
        TaskRequestEvent,
        TaskRetriedEvent,
        TaskStartedEvent,
        TaskSteeredEvent,
    )

    tasks = SUBAGENT_TASKS.get()
    if tasks is None:
        return
    if isinstance(event, TaskRequestEvent):
        delegation_id = event.tool_call_id or event.task_id
        tasks[event.task_id] = SubAgentDelegation(
            delegation_id=delegation_id, agent=event.agent_name
        )
        return
    task_id: str = cast("Any", event).task_id
    delegation = tasks.get(task_id)
    if delegation is None or getattr(event, "vetoed", False):
        return
    agent = delegation.agent
    if isinstance(event, TaskStartedEvent):
        _emit(_lifecycle(delegation, phase="started"))
        live = RUN_TASKS.get()
        if live is not None and live.reaches(task_id):
            _say_stoppable(delegation)
    elif isinstance(event, TaskCompletedEvent | TaskFailedEvent | TaskCancelledEvent):
        del tasks[task_id]
        phase: Literal["finished", "failed", "cancelled"] = (
            "finished"
            if isinstance(event, TaskCompletedEvent)
            else "failed"
            if isinstance(event, TaskFailedEvent)
            else "cancelled"
        )
        _emit(_lifecycle(delegation, phase=phase))
    elif isinstance(event, TaskBackgroundedEvent):
        _step(
            delegation,
            task_id,
            "backgrounded",
            f"{agent}: moved to the background",
            reason=event.reason,
        )
    elif isinstance(event, TaskSteeredEvent):
        _step(
            delegation,
            task_id,
            "steered",
            f"{agent}: steered",
            **task_text("message", event.message),
            source="model",
        )
    elif isinstance(event, TaskQuestionAskedEvent):
        _step(
            delegation,
            task_id,
            "question",
            f"{agent}: asked a question",
            questionId=event.question_id,
            **task_text("question", event.question),
        )
    elif isinstance(event, TaskAnsweredEvent):
        _step(
            delegation,
            task_id,
            "answered",
            f"{agent}: question answered",
            questionId=event.question_id,
            **task_text("answer", event.answer),
            source="model",
        )
    elif isinstance(event, TaskCancelRequestedEvent | TaskForceCancelRequestedEvent):
        forced = isinstance(event, TaskForceCancelRequestedEvent)
        _step(
            delegation,
            task_id,
            "cancel_requested",
            f"{agent}: cancellation requested",
            forced=forced,
            source="model",
        )
    elif isinstance(event, TaskRetriedEvent):
        _step(
            delegation,
            task_id,
            "retried",
            f"{agent}: retrying, attempt {event.attempt}",
            attempt=event.attempt,
        )


def _task_above() -> tuple[Callable[[], bool], ...]:
    """The check for the task this call runs in, if any: a plain run below it cannot see it."""
    from pydantic_ai_harness.sub_agents import DelegationTasks  # noqa: PLC0415 - optional dependency

    task_id = DelegationTasks.child_id()
    if task_id is None:
        return ()
    record = cast("Any", DelegationTasks.current()).records[task_id]
    return (lambda: record.user_stopped,)


def _crashed_inside_a_task(result: Any) -> bool:
    """Whether ``result`` names a failed task: there the harness returns a crash as text."""
    from pydantic_ai_harness.sub_agents import DelegationTasks  # noqa: PLC0415 - optional dependency

    owner = cast("Any", DelegationTasks.current())
    return owner is not None and any(
        record.outcome in ("failed", "contained", "cancelled")
        and str(result).startswith(f"Task {record.id} ")
        for record in owner.records.values()
    )


@contextmanager
def _stoppable(delegation: SubAgentDelegation) -> Generator[anyio.CancelScope]:
    """The scope a person's stop cancels, within reach of the run's stop route if it has one."""
    live, sink, scope = RUN_TASKS.get(), SUBAGENT_SINK.get(), anyio.CancelScope()
    if live is None or sink is None:
        yield scope
        return
    live.open(delegation, scope, sink)
    _say_stoppable(delegation)
    try:
        yield scope
    finally:
        live.close(delegation, scope)


def _say_stoppable(delegation: SubAgentDelegation) -> None:
    _emit(
        subagent_progress(
            delegation_id=delegation.delegation_id,
            agent=delegation.agent,
            phase="stoppable",
            status=f"{delegation.agent}: working",
        )
    )


def _step(
    delegation: SubAgentDelegation, task_id: str, phase: Any, status: str, **task: Any
) -> None:
    """Queue a task-control step for ``delegation``, naming its task."""
    _emit(
        subagent_progress(
            delegation_id=delegation.delegation_id,
            agent=delegation.agent,
            phase=phase,
            status=status,
            task={"taskId": task_id, **task},
        )
    )


def _lifecycle(
    delegation: SubAgentDelegation, *, phase: Literal["started", "finished", "failed", "cancelled"]
) -> BaseEvent:
    """The protocol event opening or closing ``delegation``."""
    return subagent_lifecycle(
        delegation_id=delegation.delegation_id,
        agent=delegation.agent,
        phase=phase,
    )


def _emit(event: BaseEvent) -> None:
    """Queue one event for the run currently streaming, if there is one."""
    sink = SUBAGENT_SINK.get()
    if sink is None:
        return
    sink.put_nowait(event)


def _emit_all(events: list[BaseEvent]) -> None:
    """Queue ``events`` in order for the run currently streaming."""
    for event in events:
        _emit(event)


def _install_handler(wrapped: Any, handler: Any) -> None:
    """Point the wrapped capability's ``event_stream_handler`` at ``handler``."""
    if not hasattr(wrapped, "event_stream_handler") or not hasattr(wrapped, "tool_name"):
        raise ImproperlyConfigured(
            "SubAgentObserver(...) takes a pydantic-ai-harness SubAgents capability; "
            f"{type(wrapped).__name__} has no event_stream_handler / tool_name to observe. "
            "Wrap the SubAgents instance itself, not the agent or the toolset."
        )
    if wrapped.event_stream_handler is not None:
        raise ImproperlyConfigured(
            "SubAgentObserver(...) needs SubAgents.event_stream_handler, and this one is "
            "already set. Observing would replace it and lose whatever it was for; call "
            "your own handler from a SubAgentObserver subclass instead."
        )
    wrapped.event_stream_handler = handler


__all__ = ["SUBAGENT_SINK", "SUBAGENT_TASKS", "SubAgentObserver"]
