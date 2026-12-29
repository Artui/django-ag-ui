from __future__ import annotations

from collections.abc import Collection
from itertools import dropwhile, takewhile
from typing import Any

from ag_ui.core import AssistantMessage, Message
from django.http import HttpRequest
from django_spec_agents.persistence.types.run_store import RunStore

from django_ag_ui.agent.calls_of import calls_of
from django_ag_ui.agent.logged_steps import logged_steps


async def noted_since(
    runs: RunStore,
    steps: Any,
    saved_by: str,
    run_id: str,
    *,
    calls: Collection[str],
    thread_id: str,
    request: HttpRequest,
) -> tuple[Message, ...]:
    records = await steps.list_runs(conversation_id=thread_id)
    since = dropwhile(lambda run: run.run_id != saved_by, records)
    between = [*takewhile(lambda run: run.run_id != run_id, since)][1:]
    found: list[Message] = []
    for run in between:
        entries = await runs.read(run.run_id, request=request)
        streamed = logged_steps(entry.event for entry in entries).streamed()
        made = [m for m in streamed if isinstance(m, AssistantMessage)]
        asked = {call.id for message in made for call in calls_of(message)}
        # A run that ended on a tool's result failed. Before 0.137.0 it was saved without its note.
        if asked.intersection(calls) and streamed[-1] is made[-1]:
            found += streamed
    return tuple(found)


__all__ = ["noted_since"]
