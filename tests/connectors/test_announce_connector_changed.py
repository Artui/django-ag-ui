from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from ag_ui.core import BaseEvent, CustomEvent
from asgiref.sync import sync_to_async
from django.db import transaction

from django_ag_ui.agent.inject_invalidation_events import inject_invalidation_events
from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.connectors import CONNECTORS_CHANGED_EVENT_NAME, announce_connector_changed
from tests.connectorapp.people import connector
from tests.skillapp.models import Tenant


async def _run(write: Callable[[], Any]) -> list[tuple[str, Any]]:
    async def tool_turn() -> AsyncIterator[BaseEvent]:
        yield CustomEvent(name="before", value=None)
        await sync_to_async(write, thread_sensitive=True)()
        yield CustomEvent(name="after", value=None)

    return [(event.name, event.value) async for event in inject_invalidation_events(tool_turn())]


@pytest.mark.django_db(transaction=True)
async def test_a_save_and_a_delete_announced_in_a_run_stream_once_each_after_commit() -> None:
    acme = await Tenant.objects.acreate(name="acme")
    held: dict[str, Any] = {}

    def write() -> None:
        with transaction.atomic():
            row = connector(acme, "Linear")
            held["id"] = str(row.pk)
            announce_connector_changed(row)
            announce_connector_changed(row)
            row.delete()
            held["queued_before_commit"] = list(INVALIDATION_SINK.get() or [])

    events = await _run(write)
    changed = (CONNECTORS_CHANGED_EVENT_NAME, {"id": held["id"], "name": "Linear"})
    assert held["queued_before_commit"] == []
    assert events == [("before", None), changed, changed, ("after", None)]


@pytest.mark.django_db(transaction=True)
async def test_a_rolled_back_write_announces_nothing() -> None:
    acme = await Tenant.objects.acreate(name="acme")

    def write() -> None:
        with contextlib.suppress(RuntimeError), transaction.atomic():
            announce_connector_changed(connector(acme, "Linear"))
            raise RuntimeError

    assert await _run(write) == [("before", None), ("after", None)]


@pytest.mark.django_db
def test_outside_a_run_nothing_is_queued(
    django_capture_on_commit_callbacks: Any,
) -> None:
    row = connector(Tenant.objects.create(name="acme"), "Linear")
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        announce_connector_changed(row)
    assert (callbacks, INVALIDATION_SINK.get()) == ([], None)
