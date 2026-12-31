from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import aclosing
from datetime import timedelta
from typing import Any, cast

from ag_ui.core import Message, ToolMessage
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django_spec_agents import IdentifierTooLongError, ResumableRunStore, RunNotParkedError
from django_spec_agents.persistence.types.run_claim import RunClaim
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai.messages import ModelMessage, ModelRequest, TextContent, UserPromptPart

from django_ag_ui.agent.partial_answer_error import PartialAnswerError
from django_ag_ui.agent.stamp_answered_by import ANSWERED_BY_FIELD
from django_ag_ui.agent.thread_busy_error import ThreadBusyError
from django_ag_ui.constants import (
    A2UI_SCHEMA_CONTEXT_DESCRIPTION,
    QUEUED_INPUT_EVENT,
    STOP_CLAIM_PREFIX,
)

ERROR_CODE = "error"
TIMED_OUT_CODE = "timed_out"
# A detached run whose lease lapsed; no run this package serves ends that way yet.
INTERRUPTED_CODE = "interrupted"
# A stop post holds a thread for a few queries, so a start waits for one and is not refused.
_STOP_WAIT_SECONDS = 2.0
_STOP_POLL_SECONDS = 0.02
IDENTIFIER_TOO_LONG_CODE = "identifier_too_long"
RUN_ERROR_CODES: frozenset[str] = frozenset(
    {ERROR_CODE, TIMED_OUT_CODE, INTERRUPTED_CODE, IDENTIFIER_TOO_LONG_CODE}
)

WAITING_MARK = "django_ag_ui_waiting"
"""The metadata key under which a run's last response names the calls it was left waiting on."""

# What pydantic-ai-harness starts the metadata it adds to a user's text with.
_HARNESS_KEYS = "pydantic-ai-harness."

STREAM_END = object()
"""Queued by the pump to say the upstream stream is exhausted.

A sentinel rather than letting ``StopAsyncIteration`` out of the pump: raised
inside a task it is not the loop-ending signal it is inside an ``async for``,
and asyncio turns it into a bare ``RuntimeError`` on the way through.
"""


class EscapedCancelError(RuntimeError):
    """A ``CancelledError`` ended a stream, though nobody cancelled the task reading it."""


def escaped_cancel(cancelled: asyncio.CancelledError) -> EscapedCancelError | None:
    """The error ``cancelled`` stands for, or ``None`` when the current task was cancelled."""
    if cast("asyncio.Task[Any]", asyncio.current_task()).cancelling():
        return None
    escaped = EscapedCancelError("a CancelledError escaped, and nobody had cancelled the run")
    escaped.__cause__ = cancelled
    return escaped


async def raise_escaped_cancel(stream: AsyncIterator[Any]) -> AsyncIterator[Any]:
    """Pass ``stream`` through, raising an escaped cancel as an error its reader can handle."""
    async with aclosing(cast("Any", stream)) as opened:
        try:
            async for item in opened:
                yield item
        except asyncio.CancelledError as cancelled:
            escaped = escaped_cancel(cancelled)
            if escaped is None:
                raise
            raise escaped from cancelled


async def pump_in_lockstep(stream: AsyncIterator[Any], out: asyncio.Queue[Any]) -> None:
    """Move ``stream`` into ``out`` one item at a time, then say how it ended."""
    try:
        async for item in stream:
            await out.put(item)
            await out.join()
        await out.put(STREAM_END)
    except asyncio.CancelledError as cancelled:
        escaped = escaped_cancel(cancelled)
        if escaped is None:
            raise
        await out.put(escaped)
    except Exception as error:
        await out.put(error)
    finally:
        aclose = getattr(stream, "aclose", None)
        if aclose is not None:
            await aclose()


def run_error_code(error: Exception) -> str:
    """The ``RUN_ERROR_CODES`` member a run that raised ``error`` ends with."""
    if isinstance(error, IdentifierTooLongError):
        return IDENTIFIER_TOO_LONG_CODE
    if isinstance(error, TimeoutError):
        return TIMED_OUT_CODE
    return ERROR_CODE


def run_error_message(error: Exception, message: str) -> str:
    """``message``, or the loop a ``DetectLoops`` stop names when ``error`` is or groups one."""
    try:
        from pydantic_ai_harness.detect_loops import LoopDetectedError  # noqa: PLC0415 - optional dependency
    except ImportError:
        return message
    found = error.subgroup(LoopDetectedError) if isinstance(error, BaseExceptionGroup) else error
    while isinstance(found, BaseExceptionGroup):
        found = found.exceptions[0]
    if not isinstance(found, LoopDetectedError):
        return message
    return f"The run was stopped in a loop ({found.loop.pattern}): {found}"


async def discard_tasks(*tasks: asyncio.Future[Any] | None) -> None:
    """Cancel whichever of ``tasks`` are still live, and wait for them to settle."""
    live = [task for task in tasks if task is not None]
    for task in live:
        task.cancel()
    await asyncio.gather(*live, return_exceptions=True)


def a2ui_validator() -> Callable[..., dict[str, Any]]:
    """The toolkit's component validator, or an error naming the ``[a2ui]`` extra."""
    try:
        from ag_ui_a2ui_toolkit.validate import validate_a2ui_components  # noqa: PLC0415 - optional dependency
    except ImportError as error:
        raise ImportError(
            "DJANGO_AG_UI['A2UI'] requires ag-ui-a2ui-toolkit: install django-ag-ui[a2ui]"
        ) from error
    return validate_a2ui_components


def usable_a2ui_catalog(value: str) -> dict[str, Any] | None:
    """The catalog ``value`` holds as JSON, when it has an id and object-valued components."""
    try:
        catalog = json.loads(value)
    except (ValueError, RecursionError):
        return None
    if not isinstance(catalog, dict):
        return None
    catalog_id = catalog.get("catalogId")
    if not isinstance(catalog_id, str) or not catalog_id:
        return None
    components = catalog.get("components")
    if not isinstance(components, dict):
        return None
    return catalog if all(isinstance(entry, dict) for entry in components.values()) else None


def posted_a2ui_catalog(run_input: Any) -> dict[str, Any] | None:
    """The catalog of the run's first A2UI schema entry, or ``None`` without a usable one."""
    entry = next(
        (e for e in run_input.context if e.description == A2UI_SCHEMA_CONTEXT_DESCRIPTION), None
    )
    return None if entry is None else usable_a2ui_catalog(entry.value)


def without_answered_by(message: Message) -> Message:
    """``message`` without a client's claim of who answered a call; only the server marks."""
    if not isinstance(message, ToolMessage):
        return message
    metadata = dict(message.metadata or {})
    if metadata.pop(ANSWERED_BY_FIELD, None) is None:
        return message
    return message.model_copy(update={"metadata": metadata or None})


def is_queued_input(event: Any) -> bool:
    """Whether a run log event is what a queued start kept for its worker, never sent out."""
    return (
        isinstance(event, dict)
        and event.get("type") == "CUSTOM"
        and event.get("name") == QUEUED_INPUT_EVENT
    )


def is_permission_refusal(error: BaseException) -> bool:
    """Whether ``error`` refuses the principal: ``PermissionDenied`` or ``NotPermitted``."""
    if isinstance(error, PermissionDenied):
        return True
    try:
        from django_service_specs.authorization.not_permitted import NotPermitted  # noqa: PLC0415 - optional dependency
    except ImportError:
        return False
    return isinstance(error, NotPermitted)


def queued_record(value: dict[str, Any]) -> dict[str, Any]:
    """The run log entry a queued start keeps for its worker; no client is sent it."""
    return {"type": "CUSTOM", "name": QUEUED_INPUT_EVENT, "value": value}


async def kept_for_worker(
    runs: RunStore, run_id: str, request: HttpRequest
) -> dict[str, Any] | None:
    """What a queued start kept as ``run_id``'s first log entry; ``None`` if it kept nothing."""
    entries = await runs.read(run_id, request=request, limit=1)
    if not entries or not is_queued_input(entries[0].event):
        return None
    return entries[0].event["value"]


def can_release(store: RunStore) -> bool:
    """Whether the store has ``release``, read off the object since a proxy fails isinstance."""
    return callable(getattr(store, "release", None))


def _claim_takes_resumes(store: RunStore) -> bool:
    """Whether ``claim`` takes ``resumes=``: owed beside a ``release``, so only a proxy is asked."""
    if inspect.getattr_static(store, "release", None) is not None:
        return True
    try:
        parameters = inspect.signature(store.claim, follow_wrapped=False).parameters.values()
    except (NameError, TypeError, ValueError):
        return True
    return any(p.name == "resumes" or p.kind is p.VAR_KEYWORD for p in parameters)


async def claim_thread(
    store: RunStore,
    thread_id: str,
    run_id: str,
    *,
    request: HttpRequest,
    lease: timedelta,
    resumes: str | None = None,
) -> RunClaim:
    """Claim the thread, once no stop post holds it; ``resumes`` a parked run only once."""
    until = time.monotonic() + _STOP_WAIT_SECONDS
    while True:
        refused: RunNotParkedError | None = None
        try:
            claim = await _claim_now(
                store, thread_id, run_id, request=request, lease=lease, resumes=resumes
            )
            holder = None if claim.claimed else claim.active_run_id
        except RunNotParkedError as error:
            refused, holder = error, error.active_run_id
        stopping = holder is not None and holder.startswith(STOP_CLAIM_PREFIX)
        if not stopping or time.monotonic() >= until:
            break
        await asyncio.sleep(_STOP_POLL_SECONDS)
    if refused is not None:
        raise refused
    return claim


async def _claim_now(
    store: RunStore,
    thread_id: str,
    run_id: str,
    *,
    request: HttpRequest,
    lease: timedelta,
    resumes: str | None,
) -> RunClaim:
    """Claim the thread, ``resumes`` passed on only where the store can say so."""
    if can_release(store) and _claim_takes_resumes(store):
        resumable = cast("ResumableRunStore", store)
        return await resumable.claim(
            thread_id, run_id, request=request, lease=lease, resumes=resumes
        )
    return await store.claim(thread_id, run_id, request=request, lease=lease)


def parked_run(state: ThreadRunState | None) -> str | None:
    """The run ``state`` is parked on, read before a claim makes the thread running."""
    if state is None or state.status is not ThreadRunStatus.WAITING:
        return None
    return state.last_run_id


def left_open(
    state: ThreadRunState | None, answered: Collection[str], *, answering: bool
) -> tuple[str, ...]:
    """The parked calls an answer leaves open; none unless it answers, or names, one of them."""
    waiting = [] if state is None else [call.tool_call_id for call in state.waiting]
    if not answering and not set(answered) & set(waiting):
        return ()
    return tuple(call for call in waiting if call not in answered)


def answered_calls(run_input: Any) -> set[str]:
    """The calls a browser input answers: its ``resume`` entries and its tool messages."""
    resumed = {entry.interrupt_id.removeprefix("int-") for entry in run_input.resume or ()}
    told = {m.tool_call_id for m in run_input.messages if isinstance(m, ToolMessage)}
    return resumed | told


def is_async_hook(hook: Any) -> bool:
    """A coroutine function or async ``__call__``: test_an_async_before_run_hook_is_refused."""
    return inspect.iscoroutinefunction(hook) or inspect.iscoroutinefunction(type(hook).__call__)


async def claim_headless(
    store: RunStore,
    thread_id: str,
    run_id: str,
    *,
    request: HttpRequest,
    lease: timedelta,
    answers: Collection[str] | None,
    admit: Callable[[HttpRequest], Awaitable[None]] | None,
) -> bool:
    """Claim for a start ``admit`` lets through; ``True`` if it resumed a park, only once."""
    state = None if answers is None else await store.get(thread_id, request=request)
    unanswered = left_open(state, answers or (), answering=True)
    if unanswered:
        raise PartialAnswerError(thread_id, unanswered)
    resumes = parked_run(state)
    if admit is not None:
        now = await store.get(thread_id, request=request)
        if now is not None and now.active_run_id is not None:
            raise ThreadBusyError(thread_id, now.active_run_id)
        await admit(request)
    try:
        claim = await claim_thread(
            store, thread_id, run_id, request=request, lease=lease, resumes=resumes
        )
    except RunNotParkedError as error:
        if error.active_run_id is None:
            raise
        raise ThreadBusyError(thread_id, error.active_run_id) from error
    if not claim.claimed:
        raise ThreadBusyError(thread_id, claim.active_run_id)
    return resumes is not None


async def give_back(store: RunStore, thread_id: str, run_id: str, *, request: HttpRequest) -> None:
    """Release a claim the store can, so the thread keeps its state, a park too; else fail it."""
    if can_release(store) and await cast("ResumableRunStore", store).release(
        thread_id, run_id, request=request
    ):
        return
    await store.finish(thread_id, run_id, RunOutcome.ERROR, request=request)


def _part_metadata(part: UserPromptPart) -> dict[str, Any] | None:
    """The first metadata a ``TextContent`` of the part carries, less a compaction's own marks."""
    content = [part.content] if isinstance(part.content, str) else part.content
    held = (item.metadata for item in content if isinstance(item, TextContent))
    marks = (_without_harness_keys(mark) for mark in held if isinstance(mark, Mapping))
    return next(filter(None, marks), None)


def _without_harness_keys(metadata: Mapping[str, Any]) -> dict[str, Any]:
    """``metadata`` as its author wrote it: a compaction adds a key to a prompt it keeps."""
    return {key: value for key, value in metadata.items() if not str(key).startswith(_HARNESS_KEYS)}


def prompt_marks(messages: Sequence[ModelMessage]) -> list[dict[str, Any] | None]:
    """Each user prompt part's metadata, in the order a dump writes their messages."""
    return [
        _part_metadata(part)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]


__all__ = [
    "answered_calls",
    "claim_headless",
    "left_open",
    "claim_thread",
    "give_back",
    "is_async_hook",
    "parked_run",
    "is_permission_refusal",
    "is_queued_input",
    "kept_for_worker",
    "queued_record",
    "ERROR_CODE",
    "EscapedCancelError",
    "IDENTIFIER_TOO_LONG_CODE",
    "INTERRUPTED_CODE",
    "RUN_ERROR_CODES",
    "run_error_message",
    "STREAM_END",
    "TIMED_OUT_CODE",
    "WAITING_MARK",
    "a2ui_validator",
    "posted_a2ui_catalog",
    "usable_a2ui_catalog",
    "discard_tasks",
    "pump_in_lockstep",
    "run_error_code",
    "without_answered_by",
    "prompt_marks",
]
