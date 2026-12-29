from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Sequence
from itertools import dropwhile, takewhile
from typing import Any

from ag_ui.core import (
    ActivityMessage,
    Message,
    ReasoningMessage,
    RunAgentInput,
    ToolMessage,
    UserMessage,
)
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.calls_of import calls_of
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.earlier_prompts import earlier_prompts
from django_ag_ui.agent.logged_start import logged_start
from django_ag_ui.agent.logged_steps import logged_steps
from django_ag_ui.agent.noted_since import noted_since
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.agent.utils import is_queued_input

# A queued start keeps the posted input ahead of the run's start and the copy after it.
_TO_THE_COPY = 3
_ENDS = frozenset({"RUN_FINISHED", "RUN_ERROR"})


async def logged_thread(
    runs: RunStore,
    run_id: str,
    *,
    steps: Any,
    history: Sequence[ModelMessage],
    posted: Sequence[Message],
    row: Sequence[Message] | None,
    saved_by: str | None,
    thread_id: str,
    request: HttpRequest,
) -> LoggedThread | None:
    """What the log of ``run_id`` says the thread held, or ``None`` (a deleted row stays so)."""
    if row is not None and saved_by is None:
        return None

    async def read(run: str, limit: int | None = None) -> list[dict[str, Any]]:
        return [entry.event for entry in await runs.read(run, request=request, limit=limit)]

    events = await read(run_id)
    started = logged_start(events)
    copy = _copy(events)
    if started is None or started.thread_id != thread_id or copy is None:
        return None
    if row is None and any(event["type"] in _ENDS for event in events):
        return None
    transcript = logged_steps(events)
    parent = _parent(events)
    follows_row = saved_by == parent
    if not transcript.streamed() and not follows_row:
        return None
    turn = _turn(copy["messages"], started)
    prompts = [m["id"] for m in copy["messages"] if m.get("role", "user") == "user"]
    asked = [name for name in prompts if name in turn]
    answers = started.resume or any(isinstance(m, ToolMessage) for m in started.messages)
    left: frozenset[str] = frozenset()
    stored = {message.id for message in row or ()}
    unsaved = any(m["id"] not in stored | turn and "role" in m for m in copy["messages"])
    if parent is not None and asked and unsaved and not answers:
        before = _copy(await read(parent, _TO_THE_COPY))
        left = _left(copy["messages"], turn, before, asked[-1])

    unread = {m["id"] for m in copy["messages"] if m.get("role") in ("activity", "reasoning")}
    unread |= {
        m.id for m in transcript.streamed() if isinstance(m, ActivityMessage | ReasoningMessage)
    }
    unread -= stored
    removed = unread - _never_stored(unread, await read(saved_by)) if unread and saved_by else ()
    calls = {c["id"] for m in copy["messages"] for c in m.get("toolCalls") or ()}
    calls -= {call.id for message in row or () for call in calls_of(message)}
    noted: tuple[Message, ...] = ()
    if parent is None and calls and saved_by is not None:
        among = {"calls": calls, "thread_id": thread_id, "request": request}
        noted = await noted_since(runs, steps, saved_by, run_id, **among)
    queued = _queued(events[0])
    edited = await _edited(copy, turn, row or (), parent, saved_by, read)
    is_unsure = not (turn | edited).isdisjoint(stored) and bool(
        stored - turn - {m["id"] for m in copy["messages"]}
    )
    continues_row = is_unsure and await _descends(parent, saved_by, read)
    whole = ThreadBeforeRun.entry([*(row or ()), *posted])["value"]["cut"].items()
    asked_since = {*prompts} - queued.keys() - (stored - turn - edited)
    lost = {(name, cut) for name, cut in copy["cut"].items() if name in asked_since} - whole

    async def asked_of(run: str) -> dict[str, UserMessage]:
        return {k: v for first in await read(run, 1) for k, v in _queued(first).items()}

    chain = {"queued": asked_of, "parent": parent, "saved_by": saved_by}
    earlier, before_it = await earlier_prompts(steps, history, lost, **chain)
    return LoggedThread(
        run_id=run_id,
        before=tuple(copy["messages"]),
        cut=copy["cut"],
        turn=turn,
        queued={**before_it, **queued},
        earlier=tuple(earlier),
        left=left,
        edited=edited,
        removed=frozenset(removed),
        noted=noted,
        follows_row=follows_row,
        continues_row=continues_row,
        transcript=transcript,
    )


def _never_stored(names: Collection[str], saved: list[dict[str, Any]]) -> set[str]:
    copy = _copy(saved)
    if copy is None:
        return {*names}
    held = {message["id"] for message in copy["messages"]}
    failed = any(event["type"] == "RUN_ERROR" for event in saved)
    # A run that failed leaves the reasoning of its own out of what it saves.
    unsaved = ReasoningMessage if failed else ()
    held |= {m.id for m in logged_steps(saved).streamed() if not isinstance(m, unsaved)}
    return {*names} - held


async def _descends(
    parent: str | None,
    saved_by: str | None,
    read: Callable[[str, int], Awaitable[list[dict[str, Any]]]],
) -> bool:
    """Whether ``parent`` is the run ``saved_by``, or went on from it through unsaved ones."""
    seen: set[str] = set()
    while parent is not None and parent != saved_by and parent not in seen:
        seen.add(parent)
        parent = _parent(await read(parent, _TO_THE_COPY))
    return parent == saved_by


async def _edited(
    copy: dict[str, Any],
    turn: Collection[str],
    row: Sequence[Message],
    parent: str | None,
    saved_by: str | None,
    read: Callable[[str, int], Awaitable[list[dict[str, Any]]]],
) -> frozenset[str]:
    """The prompts of ``copy`` that a run before this one was sent with new text, as no row says."""
    stored = ThreadBeforeRun.entry([m for m in row if isinstance(m, UserMessage)])["value"]
    held = _prompts(stored)
    said = {name: prompt for name, prompt in _prompts(copy).items() if name not in turn}
    unlike = {name for name, prompt in said.items() if held.get(name, prompt) != prompt}
    edited: set[str] = set()
    seen: set[str] = set()
    while unlike and parent is not None and parent not in seen:
        seen.add(parent)
        events = await read(parent, _TO_THE_COPY)
        before = _copy(events)
        if before is None:
            break
        earlier = _prompts(before)
        edited |= (now := {n for n in unlike if earlier.get(n, said[n]) != said[n]})
        unlike -= now
        parent = None if parent == saved_by else _parent(events)
    return frozenset(edited)


def _prompts(copy: dict[str, Any]) -> dict[str, tuple[Any, Any]]:
    """What each prompt of ``copy`` says, by id, with the digest of one that lost its files."""
    users = [m for m in copy["messages"] if m.get("role", "user") == "user"]
    return {m["id"]: (m.get("content"), copy["cut"].get(m["id"])) for m in users}


def _copy(events: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    return next((event["value"] for event in events if ThreadBeforeRun.is_entry(event)), None)


def _turn(thread: list[dict[str, Any]], started: RunAgentInput) -> frozenset[str]:
    """What the client posted, whose log leaves out a prompt that was only a file."""
    posted = {message.id for message in started.messages}
    last = takewhile(lambda m: m["id"] in posted or "role" not in m, reversed(thread))
    return frozenset(posted.union(message["id"] for message in last))


def _left(
    thread: list[dict[str, Any]],
    turn: Collection[str],
    parent: dict[str, Any] | None,
    prompt: str,
) -> frozenset[str]:
    """What ``thread`` kept of the turn that ``prompt`` had in the one the ``parent`` began on."""
    ahead = [message["id"] for message in parent["messages"]] if parent is not None else []
    if prompt not in ahead:
        return frozenset()
    known = {*ahead[: ahead.index(prompt)]}
    since = dropwhile(lambda message: message["id"] in known, thread)
    steps = takewhile(lambda m: m["id"] not in turn and m.get("role") not in ("user", None), since)
    return frozenset(message["id"] for message in steps)


def _queued(first: dict[str, Any]) -> dict[str, UserMessage]:
    """The prompts of the new turn with their files, by id, where a queue kept the input."""
    if not is_queued_input(first) or "input" not in first["value"]:
        return {}
    posted = RunAgentInput.model_validate(first["value"]["input"])
    turn = continued_history([], posted.messages)[1]
    return {message.id: message for message in turn if isinstance(message, UserMessage)}


def _parent(events: list[dict[str, Any]]) -> str | None:
    """The run that the one of ``events`` went on from; ``None`` too where its log was pruned."""
    start = next((event for event in events if event["type"] == "RUN_STARTED"), {})
    parent = start.get("parentRunId")
    return parent if isinstance(parent, str) else None


__all__ = ["logged_thread"]
