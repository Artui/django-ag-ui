from __future__ import annotations

from ag_ui.core import CustomEvent

from django_ag_ui.agent.event_timestamp import event_timestamp

CONNECTORS_CHANGED_EVENT_NAME = "ag_ui.connectors_changed"
"""``name`` of the ``CUSTOM`` event a run sends when it saved or deleted a connector.

The page refetches its connectors on it. The value is ``{"id": <pk>, "name": <name>}``.
"""


def connectors_changed(connector_id: str, name: str) -> CustomEvent:
    """The event announcing that the connector ``connector_id`` was written or removed."""
    return CustomEvent(
        name=CONNECTORS_CHANGED_EVENT_NAME,
        value={"id": connector_id, "name": name},
        timestamp=event_timestamp(),
    )


__all__ = ["CONNECTORS_CHANGED_EVENT_NAME", "connectors_changed"]
