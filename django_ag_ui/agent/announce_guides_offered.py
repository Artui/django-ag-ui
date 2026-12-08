from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

from ag_ui.core import BaseEvent, RunStartedEvent

from django_ag_ui.agent.guides_offered import guides_offered


async def announce_guides_offered(
    stream: AsyncIterator[BaseEvent], names: Sequence[str]
) -> AsyncIterator[BaseEvent]:
    """``stream`` with the ``ag_ui.guides_offered`` event right after its first ``RUN_STARTED``."""
    announced = not names
    async for event in stream:
        yield event
        if not announced and isinstance(event, RunStartedEvent):
            announced = True
            yield guides_offered(names)
