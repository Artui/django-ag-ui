from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from django_ag_ui.agent.stamp_connector_calls import CONNECTOR_FIELD
from django_ag_ui.constants import CONNECT_DOMAINS_FIELD, MCP_APPS_ACTIVITY_TYPE

_FIELDS = (CONNECTOR_FIELD, CONNECT_DOMAINS_FIELD)


def view_stamp(activity_type: str, content: Mapping[str, Any]) -> dict[str, Any]:
    """The connector stamp an ``mcp-apps`` activity's ``content`` carries, which no dump has."""
    if activity_type != MCP_APPS_ACTIVITY_TYPE:
        return {}
    return {name: content[name] for name in _FIELDS if name in content}


__all__ = ["view_stamp"]
