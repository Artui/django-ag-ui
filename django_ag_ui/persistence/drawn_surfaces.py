from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from ag_ui.core import Message, ToolMessage
from django.http import HttpRequest

from django_ag_ui.agent.a2ui_activity import a2ui_activity
from django_ag_ui.constants import A2UI_SURFACE_ID_PREFIX
from django_ag_ui.persistence.types.thread_activity import ThreadActivity


class DrawnSurfaces:
    """The [`ThreadActivitySource`][django_ag_ui.ThreadActivitySource] of the agent's A2UI surfaces.

    Pass it as ``AGUIServer(thread_activity_source=DrawnSurfaces(step_store))``. A reloaded
    thread then holds each surface its runs drew, after the tool message that drew it, and
    the surface can be saved as a widget. So does the thread a client that rejoins a run
    is sent.

    ``step_store`` is the ``request -> StepStore`` callable the server's own ``step_store=``
    takes. Pass the same object to both: a save reads the server's, so a surface that only
    another store holds is drawn again but cannot be saved. The store limits the read to the
    caller's own runs.

    A thread read lists the thread's runs once, then makes at most two reads for each run,
    however many tools it called. A forked thread also shows the surfaces drawn before the
    fork: for a call its own runs drew nothing for, the read goes on through the earlier runs
    of the thread it was forked from, with one run lookup and one listing for each such
    thread. A surface the stored thread already holds, since the client posted it back with a
    later turn, takes that copy's place.
    """

    def __init__(self, step_store: Callable[[HttpRequest], Any]) -> None:
        self._step_store = step_store

    async def activities_for(
        self, thread_id: str, *, messages: Sequence[Message], request: HttpRequest
    ) -> list[ThreadActivity]:
        """Each surface the thread's tool messages drew, placed after the message."""
        from django_ag_ui.widgets.find_drawn_surfaces import find_drawn_surfaces  # noqa: PLC0415 - needs the app registry

        calls: dict[str, str] = {}
        for message in messages:
            if isinstance(message, ToolMessage):
                calls.setdefault(message.tool_call_id, message.id)
        drawn = await find_drawn_surfaces(self._step_store(request), thread_id, calls)
        return [
            ThreadActivity(
                a2ui_activity(
                    drawn[call_id].operations, message_id=f"{A2UI_SURFACE_ID_PREFIX}{call_id}"
                ),
                after_message_id=message_id,
            )
            for call_id, message_id in calls.items()
            if call_id in drawn
        ]


__all__ = ["DrawnSurfaces"]
