from __future__ import annotations

from collections.abc import Iterable

from ag_ui.core import CustomEvent

from django_ag_ui.agent.event_timestamp import event_timestamp

GUIDES_OFFERED_EVENT_NAME = "ag_ui.guides_offered"
"""``name`` of the ``CUSTOM`` event a run sends, right after ``RUN_STARTED``, naming its guides.

The value is ``{"names": [...]}``: every guide the run offers or loaded, kept guides included,
in declared order. A guide withheld from the run is never named, and no guide text is sent.
The run's event log keeps it, and the thread keeps an activity of this type naming every
guide its runs offered, which the thread read returns as ``guides_offered``.
"""


def guides_offered(names: Iterable[str]) -> CustomEvent:
    """The event naming each guide this run offers or loaded."""
    return CustomEvent(
        name=GUIDES_OFFERED_EVENT_NAME,
        value={"names": list(names)},
        timestamp=event_timestamp(),
    )


__all__ = ["GUIDES_OFFERED_EVENT_NAME", "guides_offered"]
