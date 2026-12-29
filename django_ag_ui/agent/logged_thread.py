from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from itertools import dropwhile, takewhile
from typing import Any

from ag_ui.core import Event, Message, RunAgentInput, ToolMessage, UserMessage
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore
from pydantic import TypeAdapter

from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.logged_start import logged_start
from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.agent.utils import is_queued_input

_EVENT: TypeAdapter[Any] = TypeAdapter(Event)
_STEPS = ("TEXT_MESSAGE_", "TOOL_CALL_", "ACTIVITY_", "REASONING_")
# A queued start keeps the posted input ahead of the run's start and the copy after it.
_TO_THE_COPY = 3
_ENDS = frozenset({"RUN_FINISHED", "RUN_ERROR"})


async def logged_thread(
    runs: RunStore,
    run_id: str,
    *,
    row: Sequence[Message] | None,
    saved_by: str | None,
    thread_id: str,
    request: HttpRequest,
) -> LoggedThread | None:
    """What the log of ``run_id`` says the thread held, or ``None`` (a deleted row stays so)."""
    if row is not None and saved_by is None:
        return None
    events = [entry.event for entry in await runs.read(run_id, request=request)]
    started = logged_start(events)
    copy = _copy(events)
    if started is None or started.thread_id != thread_id or copy is None:
        return None
    if row is None and any(event["type"] in _ENDS for event in events):
        return None
    transcript = RunTranscript()
    for event in events:
        if event["type"].startswith(_STEPS):
            transcript.add(_EVENT.validate_python(event))
    if not transcript.streamed():
        return None
    turn = _turn(copy["messages"], started)
    parent = _parent(events)
    asked = [message.id for message in started.messages if isinstance(message, UserMessage)]
    answers = started.resume or any(isinstance(m, ToolMessage) for m in started.messages)
    left: frozenset[str] = frozenset()
    stored = {message.id for message in row or ()}
    unsaved = any(m["id"] not in stored | turn and "role" in m for m in copy["messages"])
    if parent is not None and asked and unsaved and not answers:
        entries = await runs.read(parent, request=request, limit=_TO_THE_COPY)
        left = _left(copy["messages"], turn, _copy(entry.event for entry in entries), asked[-1])
    return LoggedThread(
        run_id=run_id,
        before=tuple(copy["messages"]),
        cut=copy["cut"],
        turn=turn,
        queued=_queued(events[0]),
        left=left,
        follows_row=saved_by is not None and saved_by == parent,
        transcript=transcript,
    )


def _copy(events: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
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
    start = next(event for event in events if event["type"] == "RUN_STARTED")
    parent = start.get("parentRunId")
    return parent if isinstance(parent, str) else None


__all__ = ["logged_thread"]
