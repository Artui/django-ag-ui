from __future__ import annotations

from django_spec_agents.contrib.store.models import StoredRunEvent

from django_ag_ui.constants import QUEUED_INPUT_EVENT


async def queued_by_an_older_release() -> None:
    """Take out of each queued run's input that its thread was stored, as 0.150.0 did not say."""
    async for kept in StoredRunEvent.objects.filter(event__name=QUEUED_INPUT_EVENT):
        assert kept.event["value"].pop("thread_stored") is True
        await kept.asave()


__all__ = ["queued_by_an_older_release"]
