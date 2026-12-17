from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from ag_ui.core import BaseEvent, CustomEvent
from asgiref.sync import sync_to_async
from django.db import transaction

from django_ag_ui import SKILLS_CHANGED_EVENT_NAME
from django_ag_ui.agent.inject_invalidation_events import inject_invalidation_events
from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.skills import announce_skill_changed
from tests.skillapp.models import Tenant
from tests.skillapp.people import skill


async def _run(write: Callable[[], Any]) -> list[tuple[str, Any]]:
    async def tool_turn() -> AsyncIterator[BaseEvent]:
        yield CustomEvent(name="before", value=None)
        await sync_to_async(write, thread_sensitive=True)()
        yield CustomEvent(name="after", value=None)

    return [(event.name, event.value) async for event in inject_invalidation_events(tool_turn())]


@pytest.mark.django_db(transaction=True)
async def test_a_skill_a_host_tool_saves_in_a_run_streams_once_after_commit() -> None:
    acme = await Tenant.objects.acreate(name="acme")
    held: dict[str, Any] = {}

    def write() -> None:
        with transaction.atomic():
            row = skill(acme, "triage")
            row.name = "triage-v2"
            row.save(update_fields=["name"])
            announce_skill_changed(row)
            held["queued_before_commit"] = list(INVALIDATION_SINK.get() or [])

    events = await _run(write)
    changed = (SKILLS_CHANGED_EVENT_NAME, {"name": "triage-v2"})
    assert held["queued_before_commit"] == []
    assert events == [("before", None), changed, ("after", None)]


@pytest.mark.django_db(transaction=True)
async def test_a_rolled_back_skill_save_announces_nothing() -> None:
    acme = await Tenant.objects.acreate(name="acme")

    def write() -> None:
        with contextlib.suppress(RuntimeError), transaction.atomic():
            announce_skill_changed(skill(acme, "triage"))
            raise RuntimeError

    assert await _run(write) == [("before", None), ("after", None)]


@pytest.mark.django_db
def test_a_skill_saved_outside_a_run_queues_nothing(
    django_capture_on_commit_callbacks: Any,
) -> None:
    row = skill(Tenant.objects.create(name="acme"), "triage")
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        announce_skill_changed(row)
    assert (callbacks, INVALIDATION_SINK.get()) == ([], None)
