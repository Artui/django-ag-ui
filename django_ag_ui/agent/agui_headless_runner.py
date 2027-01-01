from __future__ import annotations

import asyncio
import dataclasses
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from copy import copy
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from ag_ui.core import RunAgentInput, UserMessage
from asgiref.sync import sync_to_async
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django_spec_agents.child_sessions.types.child_session import ChildSession
from django_spec_agents.child_sessions.types.child_session_index import ChildSessionIndex
from django_spec_agents.headless.types.firing_queue import FiringQueue
from django_spec_agents.headless.types.headless_firing import HeadlessFiring
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.headless.types.headless_start import HeadlessStart
from django_spec_agents.headless.types.run_stop import RunStop
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.utils import owner_id_for
from pydantic_ai._cancel import provide_run_deadline
from pydantic_ai.capabilities import AbstractCapability

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.constants import QUEUED_RUN_LEASE, RUN_HEADLESS_SPEC, SERVER_RUN_PROTOCOL


class AGUIHeadlessRunner:
    """A [`HeadlessRunner`][django_spec_agents.HeadlessRunner] over this package's mounts.

    Each mount is keyed by its ``AGUIServer(id=)``, and is checked when the runner is
    built: a headless run needs the mount's ``run_store=``, its ``step_store=``, and a
    conversation store that persists without a browser session. A run takes
    ``timeout=`` and a principal that is a user; an anonymous one is refused, since
    its owner scope needs a browser session. The caller authorizes the run: the
    mount's ``get_user``, ``authorize``, ``throttle`` and ``before_run`` are not consulted. Its
    ``headless_throttle`` is, by each run but one taken up by its ``run_id``.

    The prompt is the run's only new message; the thread's stored conversation, loaded
    once the run holds the thread, is its history, and it carries no client tools. A
    ``parent`` and ``lineage`` are saved on the child's conversation before ``start`` returns,
    and every run of the thread, the first included, composes the bounds they describe.
    ``answers`` resumes a thread parked on a question with no new prompt. After a run's end
    is recorded, mail that arrived during a run that did not fail wakes its thread.
    ``parent_run_id`` is stamped on the run's ``RUN_STARTED`` as ``parentRunId``, and a
    ``routine_id`` is saved on the thread's conversation as ``parent`` is.

    With a ``queue``, ``start`` claims the thread for ``queued_lease``, then enqueues
    ``spec_name`` for a worker, whose runner takes the claim up by its ``run_id``.

    With an ``index``, it answers ``children`` and ``delete_thread`` across its mounts, and
    every mount's conversation store must be an ``UnlinkableConversationStore``. A child is
    found in the mount whose id is its scope, or, in an unscoped store, its parent's mount.
    """

    accepts_prompt_metadata = True

    def __init__(
        self,
        *servers: AGUIServer,
        queue: FiringQueue | None = None,
        spec_name: str = RUN_HEADLESS_SPEC,
        queued_lease: timedelta = QUEUED_RUN_LEASE,
        index: ChildSessionIndex | None = None,
    ) -> None:
        self._queue = queue
        self._index = index
        self._spec_name = spec_name
        self._queued_lease = queued_lease
        self._inbox_held = False
        self._servers: dict[str, AGUIServer] = {}
        for server in servers:
            server.check_headless()
            assert server.id is not None
            if server.id in self._servers:
                raise ImproperlyConfigured(f"two mounts share the id {server.id!r}")
            self._servers[server.id] = server
            # ..._refuses_a_mount_that_cannot_unlink, ..._without_an_index_keeps_a_mount_...
            if index is not None and not server.unlinks:
                raise ImproperlyConfigured(
                    f"mount {server.id!r} cannot unlink a child: index= needs a conversation "
                    "store with unlink_parent"
                )

    @property
    def queued(self) -> bool:
        """Whether ``start`` enqueues the run for a worker rather than start it here."""
        return self._queue is not None

    async def start(
        self,
        agent_id: str,
        prompt: str,
        principal: Any,
        *,
        timeout: float,
        thread_id: str | None = None,
        parent: ThreadRef | None = None,
        lineage: ChildLineageRecord | None = None,
        capabilities: Sequence[AbstractCapability[Any]] = (),
        answers: Mapping[str, str] | None = None,
        parent_run_id: str | None = None,
        routine_id: str | None = None,
        prompt_metadata: Mapping[str, str] | None = None,
    ) -> HeadlessStart:
        """Start the run and return once it has claimed its thread; it goes on elsewhere.

        Inside a ``run_to_first_stop``, that call waits for the run. Once its ``timeout`` has
        passed, a run it started gets a ``RuntimeError`` here instead, unless there is a ``queue``.
        """
        if self._queue is not None:
            return await self._enqueue(
                self._queue,
                agent_id,
                prompt,
                principal,
                timeout,
                thread_id,
                parent,
                lineage,
                capabilities,
                answers,
                parent_run_id,
                routine_id,
                prompt_metadata,
            )
        server, request, run_input = self._prepare(
            agent_id, prompt, principal, timeout, thread_id, answers=answers, mark=prompt_metadata
        )
        with _further_run() as job:
            owner = await server.start_headless(
                request,
                run_input,
                timeout=timeout,
                capabilities=capabilities,
                parent=parent,
                lineage=lineage,
                answers=answers,
                parent_run_id=parent_run_id,
                routine_id=routine_id,
                after_finish=await server.waker(
                    request, run_input.thread_id, runner=self, timeout=timeout, lineage=lineage
                ),
                outlives_caller=True,
            )
            if job is not None:
                job.started.append(owner.start())
        return HeadlessStart(thread_id=run_input.thread_id, run_id=run_input.run_id)

    async def run_to_first_stop(
        self,
        agent_id: str,
        prompt: str,
        principal: Any,
        *,
        timeout: float,
        thread_id: str | None = None,
        parent: ThreadRef | None = None,
        lineage: ChildLineageRecord | None = None,
        capabilities: Sequence[AbstractCapability[Any]] = (),
        run_id: str | None = None,
        answers: Mapping[str, str] | None = None,
        parent_run_id: str | None = None,
        routine_id: str | None = None,
        prompt_metadata: Mapping[str, str] | None = None,
    ) -> RunStop:
        """Run until it ends; a ``run_id`` takes up the claim a queued ``start`` made.

        It returns once every run started inside it has ended too: a caller's loop may close
        behind it, which would cancel them.
        """
        async with _job(timeout):
            server, request, run_input = self._prepare(
                agent_id,
                prompt,
                principal,
                timeout,
                thread_id,
                run_id,
                answers=answers,
                mark=prompt_metadata,
            )
            thread, run = run_input.thread_id, run_input.run_id
            if run_id is not None and not await server.take_up_queued(request, thread, run):
                return RunStop(thread_id=thread, run_id=run, outcome=RunOutcome.CANCELLED)
            try:
                kept = None if run_id is None else await server.queued_mark(request, run)
                waking = _RunsToFirstStop(self)
                waker = await server.waker(
                    request,
                    thread,
                    runner=cast("HeadlessRunner", waking),
                    timeout=timeout,
                    kept=kept,
                    lineage=lineage,
                )
                # A wake now would find the inbox held: the wake that holds it wakes again.
                waker = None if waker is None or self._inbox_held else waking.until_read(waker)
                stored = None if run_id is None else await server.queued_input(request, run)
                if stored is not None:
                    owner = await server.start_queued(
                        request, stored, timeout=timeout, after_finish=waker
                    )
                elif not prompt and not answers:
                    raise LookupError(
                        f"run {run!r} has no prompt, no answers and no kept browser input"
                    )
                else:
                    owner = await server.start_headless(
                        request,
                        run_input,
                        timeout=timeout,
                        capabilities=capabilities,
                        parent=parent,
                        lineage=lineage,
                        adopt=run_id is not None,
                        answers=answers,
                        parent_run_id=parent_run_id,
                        routine_id=routine_id,
                        after_finish=waker,
                    )
            except BaseException:
                await server.abandon_queued(request, thread, run)
                raise
            outcome = await owner.wait()
            return RunStop(thread_id=thread, run_id=run, outcome=outcome, waiting=owner.waiting)

    async def cancel(self, thread_id: str, principal: Any) -> bool:
        """Record a cancel for the thread's live run; ``False`` if no run holds it."""
        cancelled = False
        for server in self._servers.values():
            request = self._request(server, principal)
            cancelled = await server.request_cancel(thread_id, request=request) or cancelled
        return cancelled

    async def children(self, agent_id: str, thread_id: str, principal: Any) -> list[ChildSession]:
        """The principal's child sessions the thread on the mount ``agent_id`` started."""
        index = self._child_index()
        server = self._mount(agent_id)
        request = self._request(server, principal)
        return await index.children(ThreadRef(thread_id, agent_id), request=request)

    async def delete_thread(self, agent_id: str, thread_id: str, principal: Any) -> None:
        """Delete the thread on the mount ``agent_id``, keeping its children.

        Every live descendant gets a cancel recorded in its own mount, and each direct child
        is unlinked there; an idle one is not cancelled. The tree is resolved before anything
        changes, so a child in a scope no mount serves raises ``LookupError`` and changes nothing.
        """
        index = self._child_index()
        server = self._mount(agent_id)
        tree = await self._descendants(index, server, thread_id, principal, direct=True)
        for mount, child, direct in tree:
            request = self._request(mount, principal)
            if child.live:
                await mount.request_cancel(child.thread.thread_id, request=request)
            if direct:
                await mount.unlink_parent(child.thread.thread_id, request=request)
        await server.delete_conversation(thread_id, request=self._request(server, principal))

    async def _descendants(
        self,
        index: ChildSessionIndex,
        server: AGUIServer,
        thread_id: str,
        principal: Any,
        *,
        direct: bool,
    ) -> list[tuple[AGUIServer, ChildSession, bool]]:
        assert server.id is not None
        request = self._request(server, principal)
        found: list[tuple[AGUIServer, ChildSession, bool]] = []
        for child in await index.children(ThreadRef(thread_id, server.id), request=request):
            scope = child.thread.scope
            mount = server if scope is None else self._mount(scope)
            found.append((mount, child, direct))
            found += await self._descendants(
                index, mount, child.thread.thread_id, principal, direct=False
            )
        return found

    def _child_index(self) -> ChildSessionIndex:
        if self._index is None:
            raise ImproperlyConfigured("child sessions across mounts need the runner's index=")
        return self._index

    def _mount(self, agent_id: str) -> AGUIServer:
        server = self._servers.get(agent_id)
        if server is None:
            raise LookupError(f"no headless mount has the id {agent_id!r}")
        return server

    async def _enqueue(
        self,
        queue: FiringQueue,
        agent_id: str,
        prompt: str,
        principal: Any,
        timeout: float,
        thread_id: str | None,
        parent: ThreadRef | None,
        lineage: ChildLineageRecord | None,
        capabilities: Sequence[AbstractCapability[Any]],
        answers: Mapping[str, str] | None,
        parent_run_id: str | None,
        routine_id: str | None,
        prompt_metadata: Mapping[str, str] | None,
    ) -> HeadlessStart:
        if capabilities:
            raise ValueError(
                "a queued headless start carries no capabilities=: they cannot cross a queue"
            )
        server, request, run_input = self._prepare(
            agent_id, prompt, principal, timeout, thread_id, answers=answers
        )
        mark = await server.inbox_mark(request, run_input.thread_id)
        parked = await server.claim_queued(
            request,
            run_input,
            lease=self._queued_lease,
            parent=parent,
            lineage=lineage,
            routine_id=routine_id,
            inbox_mark=mark,
            answers=answers,
        )
        firing = HeadlessFiring(
            agent_id,
            prompt,
            timeout,
            run_input.thread_id,
            parent,
            lineage,
            run_input.run_id,
            None if answers is None else dict(answers),
            mark,
            parent_run_id,
            routine_id,
            None if prompt_metadata is None else dict(prompt_metadata),
        )
        params = dataclasses.asdict(firing)
        if lineage is not None:
            # A worker of an older release refuses a start that names a field it does not know.
            params["lineage"] = lineage.to_json()
        try:
            await sync_to_async(queue.enqueue)(self._spec_name, params, actor=principal)
        except BaseException:
            await server.abandon_queued(
                request, run_input.thread_id, run_input.run_id, release=parked
            )
            raise
        return HeadlessStart(thread_id=run_input.thread_id, run_id=run_input.run_id)

    def _prepare(
        self,
        agent_id: str,
        prompt: str,
        principal: Any,
        timeout: float,
        thread_id: str | None,
        run_id: str | None = None,
        *,
        answers: Mapping[str, str] | None = None,
        mark: Mapping[str, str] | None = None,
    ) -> tuple[AGUIServer, Any, RunAgentInput]:
        if not timeout > 0:
            raise ValueError(f"a headless run needs a positive timeout=, not {timeout!r}")
        server = self._mount(agent_id)
        request = self._request(server, principal)
        run_input = RunAgentInput(
            thread_id=thread_id or uuid.uuid4().hex,
            run_id=run_id or uuid.uuid4().hex,
            protocol_version=SERVER_RUN_PROTOCOL,
            state=None,
            messages=[] if answers else [_prompt(prompt, mark)],
            tools=[],
            context=[],
            forwarded_props=None,
        )
        return server, request, run_input

    @staticmethod
    def _request(server: AGUIServer, principal: Any) -> Any:
        request = server.headless_request(principal)
        if owner_id_for(request) is None:
            raise PermissionDenied("a headless run needs an authenticated principal")
        return request


class _RunsToFirstStop:
    """Wakes by running to the first stop, for a run whose loop may end once it returns.
    ``wake_thread`` holds the inbox of a thread it resumes with answers until ``start`` returns, so
    that run reads no other mail, and the thread is woken again once the inbox is free."""

    accepts_prompt_metadata = True
    start_lasts_the_run = True

    def __init__(self, runner: AGUIHeadlessRunner) -> None:
        self._runner = runner
        self._resumed: RunOutcome | None = None

    async def start(
        self, agent_id: str, prompt: str, principal: Any, **options: Any
    ) -> HeadlessStart:
        runner = copy(self._runner)
        runner._inbox_held = "answers" in options
        with _further_run():
            stop = await runner.run_to_first_stop(agent_id, prompt, principal, **options)
        self._resumed = stop.outcome if runner._inbox_held else None
        return HeadlessStart(thread_id=stop.thread_id, run_id=stop.run_id)

    def until_read(
        self, waker: Callable[[RunOutcome], Awaitable[None]]
    ) -> Callable[[RunOutcome], Awaitable[None]]:
        """``waker``, called again after each resume it made, with how the resumed run ended."""

        async def wake(outcome: RunOutcome) -> None:
            await waker(outcome)
            if (ended := self._take_resumed()) is not None:
                await waker(ended)
            while (ended := self._take_resumed()) is not None:
                # Not the job's own any more, so a thread answered each time it asks still ends.
                with _further_run():
                    await waker(ended)

        return wake

    def _take_resumed(self) -> RunOutcome | None:
        resumed, self._resumed = self._resumed, None
        return resumed


class _Job:
    """One ``run_to_first_stop`` and the runs started inside it, whichever runner starts them."""

    def __init__(self, timeout: float) -> None:
        self.loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        self.deadline = self.loop.time() + timeout
        self.started: list[asyncio.Task[RunOutcome]] = []


# Set over the deadline a run would else inherit from the run it is started inside.
_NO_DEADLINE = datetime.max.replace(tzinfo=UTC)

# The job this code runs in, and whether it is the job's own run rather than one started inside it.
_JOB: ContextVar[tuple[_Job, bool] | None] = ContextVar("django_ag_ui_headless_job", default=None)


def _current_job() -> tuple[_Job, bool] | None:
    """The job to answer to; ``None`` once it has returned, and on another loop than its own."""
    current = _JOB.get()
    if current is None or current[0].loop is not asyncio.get_running_loop():
        return None
    return current


@asynccontextmanager
async def _job(timeout: float) -> AsyncGenerator[None]:
    if _current_job() is not None:
        yield
        return
    job = _Job(timeout)
    token = _JOB.set((job, True))
    try:
        yield
        while job.started:
            # Not awaited itself: a started run that is cancelled is not this one's end.
            await asyncio.wait({job.started.pop()})
    finally:
        job.loop = None
        _JOB.reset(token)


@contextmanager
def _further_run() -> Generator[_Job | None]:
    """Only the job's own run may start one past its timeout, so mutual wakes end."""
    current = _current_job()
    if current is None:
        yield None
        return
    job, own = current
    if not own and asyncio.get_running_loop().time() >= job.deadline:
        raise RuntimeError(
            "this worker's job has run for its timeout=, so a run it started starts no other"
        )
    token = _JOB.set((job, False))
    try:
        with provide_run_deadline(_NO_DEADLINE):
            yield job
    finally:
        _JOB.reset(token)


def _prompt(prompt: str, mark: Mapping[str, str] | None) -> UserMessage:
    """The run's new user message, carrying ``mark`` as metadata the model never sees."""
    metadata = None if mark is None else dict(mark)
    return UserMessage(id=uuid.uuid4().hex, content=prompt, metadata=metadata)


__all__ = ["AGUIHeadlessRunner"]
