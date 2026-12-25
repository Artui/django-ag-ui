from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from ag_ui.core import CustomEvent

from django_ag_ui.agent.event_timestamp import event_timestamp

CONNECTORS_NEED_CONNECT_EVENT_NAME = "ag_ui.connectors_need_connect"
"""``name`` of the ``CUSTOM`` event a run sends when connectors left it for want of a credential.

The value is ``{"connectors": [...]}``, each entry the object a connector tool call's
``CONNECTOR_FIELD`` carries, less ``canAlwaysAllow``. The page offers Connect for each; it
is never stored with the thread.
"""


def connectors_need_connect(connectors: Iterable[Mapping[str, Any]]) -> CustomEvent:
    """The event naming each connector this run could not connect for the caller."""
    return CustomEvent(
        name=CONNECTORS_NEED_CONNECT_EVENT_NAME,
        value={"connectors": [dict(connector) for connector in connectors]},
        timestamp=event_timestamp(),
    )


__all__ = ["CONNECTORS_NEED_CONNECT_EVENT_NAME", "connectors_need_connect"]
