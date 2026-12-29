from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

from ag_ui.core import (
    BaseEvent,
    Message,
    ReasoningMessageContentEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    TextMessageContentEvent,
    ToolCallArgsEvent,
)
from asgiref.sync import AsyncToSync
from django.http import HttpRequest
from django.utils import timezone
from django_spec_agents.persistence.types.run_claim import RunClaim
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from pydantic_ai import CancellationToken
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.live_feed import LiveFeed
from django_ag_ui.agent.live_runs import LiveRuns
from django_ag_ui.agent.live_tasks import RUN_TASKS
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.utils import STREAM_END, claim_thread, discard_tasks, escaped_cancel
from django_ag_ui.agent.without_file_activities import without_file_activities
from django_ag_ui.constants import RUN_LEASE

_logger = logging.getLogger("django_ag_ui.agent")

# A lease is renewed three times over, so one slow write never lapses it.
_WATCH_SECONDS = RUN_LEASE.total_seconds() / 3
_DELTA_FLUSH_SECONDS = 0.5
# Past its lease the thread is free anyway, so recording the run's end is not waited for longer.
_FINISH_SECONDS = RUN_LEASE.total_seconds()

_Delta = TextMessageContentEvent | ToolCallArgsEvent | ReasoningMessageContentEvent
_DELTAS = (TextMessageContentEvent, ToolCallArgsEvent, ReasoningMessageContentEvent)


class RunOwner:
    """Runs a run's pipeline in its own task; a ``run_store`` adds claim, log and cancel."""

    def __init__(
        self,
        events: AsyncIterator[BaseEvent],
        *,
        native_events: AsyncIterator[Any],
        racing_stages: Sequence[AsyncIterator[Any]] = (),
        on_cancel: Callable[[], Awaitable[None]],
        on_failure: Callable[[Exception], Awaitable[BaseEvent]],
        ended: Callable[[], RunOutcome | None],
        waiting: Callable[[], tuple[RunWaiting, ...]] = tuple,
        token: CancellationToken,
        run_store: RunStore | None = None,
        request: HttpRequest | None = None,
        thread_id: str = "",
        run_id: str = "",
        run_input: RunAgentInput | None = None,
        began_on: Callable[[], Sequence[Message]] | None = None,
        on_begin: Any = None,
        live_runs: LiveRuns | None = None,
        preserve_file_data: bool = False,
    ) -> None:
        self._events = events
        self._native = native_events
        self._racing = tuple(racing_stages)
        self._on_cancel = on_cancel
        self._on_failure = on_failure
        self._ended = ended
        self._waiting = waiting
        self._parked: tuple[RunWaiting, ...] = ()
        self._token = token
        self._store = run_store
        self._request = request
        self._thread_id = thread_id
        self._run_id = run_id
        self._echo = None if run_input is None else _echo(run_input, preserve_file_data)
        self._began_on = began_on
        self._on_begin = on_begin
        self._live: asyncio.Queue[Any] | None = asyncio.Queue()
        self._task: asyncio.Task[RunOutcome] | None = None
        self._live_runs = live_runs
        self._feed: LiveFeed | None = None
        self._pending: _Delta | None = None
        self._pending_since = 0.0
        self._running = False
        self._after_finish: Callable[[RunOutcome], Awaitable[None]] | None = None

    async def claim(self, *, resumes: str | None = None) -> RunClaim:
        """Take the thread for this run; a loss names the run that holds it."""
        assert self._store is not None and self._request is not None
        return await claim_thread(
            self._store,
            self._thread_id,
            self._run_id,
            request=self._request,
            lease=RUN_LEASE,
            resumes=resumes,
        )

    def after_finish(self, callback: Callable[[RunOutcome], Awaitable[None]]) -> None:
        """Call ``callback`` with the outcome once the run's end is recorded and delivered."""
        self._after_finish = callback

    def start(self, *, outlives_caller: bool = False) -> asyncio.Task[RunOutcome]:
        """Start the run's task once; ``outlives_caller`` frees it of the view's executor."""
        if self._task is None:
            if not outlives_caller:
                self._task = asyncio.ensure_future(self._own())
            else:
                context = contextvars.copy_context()
                context.run(setattr, AsyncToSync.executors, "current", None)
                self._task = asyncio.get_running_loop().create_task(self._own(), context=context)
        return self._task

    @property
    def waiting(self) -> tuple[RunWaiting, ...]:
        """Every call the run parked on, once it has finished ``WAITING``; empty otherwise."""
        return self._parked

    async def wait(self) -> RunOutcome:
        """How the run ended, once it has."""
        return await asyncio.shield(self.start())

    async def subscribe(self) -> AsyncIterator[BaseEvent]:
        """The run's events as they happen, for the one subscriber it has."""
        queue = self._live
        assert queue is not None
        self.start()
        while True:
            item = await queue.get()
            if item is STREAM_END:
                return
            yield item

    async def detach(self) -> None:
        """Let the subscriber go; the run carries on and keeps logging."""
        self._live = None

    async def cancel(self) -> None:
        """End the run now: close its stages, then persist and audit the partial."""
        self._live = None
        task = self.start()
        if not self._running:
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _own(self) -> RunOutcome:
        self._running = True
        outcome = RunOutcome.COMPLETED
        ended = False
        failure: Exception | None = None
        watcher = None if self._store is None else asyncio.ensure_future(self._watch())
        if self._store is not None and self._live_runs is not None:
            assert self._request is not None
            self._feed = self._live_runs.open(self._request, self._thread_id, self._run_id)
        RUN_TASKS.set(None if self._feed is None else self._feed.tasks)
        try:
            async for event in self._events:
                if isinstance(event, RunErrorEvent):
                    outcome = RunOutcome.ERROR
                ended = ended or isinstance(event, (RunErrorEvent, RunFinishedEvent))
                self._deliver(event)
                await self._log(event)
            ended = True
            await self._log(None)
            outcome = self._ended() or outcome
            if outcome is RunOutcome.WAITING:
                self._parked = self._waiting()
        except asyncio.CancelledError as cancelled:
            escaped = escaped_cancel(cancelled)
            if escaped is None:
                outcome = RunOutcome.CANCELLED
                raise
            outcome, failure = RunOutcome.ERROR, escaped
        except Exception as error:
            outcome, failure = RunOutcome.ERROR, error
        finally:
            last = await self._wind_down(ended, failure)
            await _quietly(discard_tasks(watcher), "stopping a run's watcher")
            await self._finish(outcome)
            if self._feed is not None:
                self._feed.close()
            # Last, so a subscriber's loop ending (as under WSGI) never cuts the bookkeeping.
            for item in last:
                self._deliver(item)
            if self._after_finish is not None:
                await _quietly(self._after_finish(outcome), "acting on a run's end")
        return outcome

    async def _wind_down(self, ended: bool, failure: Exception | None) -> list[Any]:
        """Close the stages and finalize a run cut short; what its subscriber is still owed."""
        if failure is not None:
            _logger.error("django-ag-ui: run %s failed", self._run_id, exc_info=failure)
        if self._pending is not None:
            await _quietly(self._log(None), "logging a run's held text")
        for stage in (self._events, *self._racing):
            await _close_quietly(stage, "stream stage")
        await _close_quietly(self._native, "provider stream")
        if ended:
            return [STREAM_END]
        if failure is not None:
            return [await self._on_failure(failure), STREAM_END]
        await _quietly(self._on_cancel(), "finalizing a cancelled run")
        return [STREAM_END]

    def _deliver(self, item: Any) -> None:
        if self._live is not None:
            self._live.put_nowait(item)

    async def _log(self, event: BaseEvent | None) -> None:
        """Append ``event``, holding a delta back to merge with the next of its message or call."""
        if isinstance(event, RunStartedEvent) and self._on_begin is not None:
            await self._log_event(event)
            try:
                await self._on_begin()
            except Exception:
                _logger.exception("the start of run %s was not stored", self._run_id)
            return
        await self._log_event(event)

    async def _log_event(self, event: BaseEvent | None) -> None:
        if self._store is None:
            return
        held = self._pending
        if isinstance(event, _DELTAS):
            if held is not None and _merges(held, event):
                merged = held.model_copy(update={"delta": held.delta + event.delta})
                self._pending = merged
                if time.monotonic() - self._pending_since >= _DELTA_FLUSH_SECONDS:
                    self._pending = None
                    await self._append([merged])
                return
            self._pending, self._pending_since = event, time.monotonic()
            if held is not None:
                await self._append([held])
            return
        self._pending = None
        batch = [e for e in (held, event) if e is not None]
        if batch:
            await self._append(batch)

    async def _append(self, events: list[BaseEvent]) -> None:
        echoed = [self._echoing(e) for e in events]
        dumped = [e.model_dump(mode="json", by_alias=True, exclude_none=True) for e in echoed]
        if self._began_on is not None and isinstance(events[-1], RunStartedEvent):
            try:
                # One append, so no reader sees the start without the copy; else it goes alone.
                await self._write([*dumped, ThreadBeforeRun.entry(self._began_on())])
                return
            except Exception:
                _logger.exception("django-ag-ui: run %s logs no copy of its thread", self._run_id)
        await self._write(dumped)

    async def _write(self, dumped: list[dict[str, Any]]) -> None:
        assert self._store is not None and self._request is not None
        appended = await self._store.append(self._run_id, dumped, request=self._request)
        if appended is None:
            _logger.warning("django-ag-ui: run %s lost its thread; cancelling it", self._run_id)
            self._token.cancel()
        elif self._feed is not None:
            first, now = appended - len(dumped) + 1, timezone.now()
            entries = [RunLogEntry(first + i, e, now) for i, e in enumerate(dumped)]
            self._feed.publish(entries)

    def _echoing(self, event: BaseEvent) -> BaseEvent:
        """The logged copy of a run start carries the new turn, so a replay can show it."""
        if isinstance(event, RunStartedEvent) and self._echo is not None:
            return event.model_copy(update={"input": self._echo})
        return event

    async def _watch(self) -> None:
        """Keep the lease, and trip the run's token on a recorded cancel or a lost claim."""
        assert self._store is not None and self._request is not None
        while True:
            await asyncio.sleep(_WATCH_SECONDS)
            kept = await self._store.renew(
                self._thread_id, self._run_id, request=self._request, lease=RUN_LEASE
            )
            state = await self._store.get(self._thread_id, request=self._request)
            if not kept or (state is not None and state.cancel_requested):
                self._token.cancel()
                return

    async def _finish(self, outcome: RunOutcome) -> None:
        if self._store is None:
            return
        assert self._request is not None
        waiting = self._parked if outcome is RunOutcome.WAITING else ()
        finish = self._store.finish(
            self._thread_id, self._run_id, outcome, request=self._request, waiting=waiting
        )
        write = asyncio.ensure_future(finish)
        if await _settles(write, _FINISH_SECONDS):
            await _quietly(write, "recording how a run ended")
        else:
            write.cancel()
            _logger.error("django-ag-ui: gave up recording how run %s ended", self._run_id)


def _merges(held: _Delta, event: _Delta) -> bool:
    """Whether ``event`` continues ``held``: the same kind of delta, of the same message or call."""
    if type(held) is not type(event):
        return False
    if isinstance(held, ToolCallArgsEvent):
        return held.tool_call_id == getattr(event, "tool_call_id", None)
    return held.message_id == getattr(event, "message_id", None)


def _echo(run_input: RunAgentInput, files: bool) -> RunAgentInput:
    """``run_input`` cut to its new turn, without inline bytes, tools, context or state."""
    _, new_turn = continued_history([], run_input.messages, preserve_file_data=files)
    messages = without_file_activities(strip_binary_content(new_turn), (FILE_ACTIVITY_TYPE,))
    update = {"messages": messages, "tools": [], "context": []}
    return run_input.model_copy(update={**update, "state": None, "forwarded_props": None})


async def _close_quietly(iterator: AsyncIterator[Any], what: str) -> None:
    aclose = getattr(iterator, "aclose", None)
    if aclose is not None:
        await _quietly(aclose(), f"closing a cancelled run's {what}")


async def _settles(task: asyncio.Future[Any], seconds: float) -> bool:
    """Whether ``task`` ends within ``seconds``, which a cancel of the caller does not cut short."""
    clock = asyncio.get_running_loop().time
    deadline = clock() + seconds
    while not task.done() and (left := deadline - clock()) > 0:
        try:
            await asyncio.wait({task}, timeout=left)
        except asyncio.CancelledError:
            continue
    return task.done()


async def _quietly(awaitable: Awaitable[Any], what: str) -> None:
    """Await ``awaitable``, logging a failure rather than raising it."""
    try:
        await awaitable
    except (Exception, asyncio.CancelledError):
        _logger.exception("django-ag-ui: error while %s", what)


__all__ = ["RunOwner"]
