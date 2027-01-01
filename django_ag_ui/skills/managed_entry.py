from __future__ import annotations

import json
import logging
from typing import Any

from django.core.serializers.json import DjangoJSONEncoder
from django.http import HttpRequest
from django_spec_agents.types.managed_link import ManagedLink
from django_spec_agents.utils import who_manages

from django_ag_ui.agent.type_names import type_names

_logger = logging.getLogger(__name__)


def managed_entry(policy: object, request: HttpRequest, row: Any) -> dict[str, dict[str, Any]]:
    try:
        managed = who_manages(policy, request, row)
    except Exception as error:
        _warn("Who manages %s %r is unknown: %s.", row, error)
        return {}
    if managed is None or not managed.by.strip():
        return {}
    # A host's own type may have only `by`, or a field of its own under one of these names.
    reason, link = getattr(managed, "reason", None), getattr(managed, "link", None)
    told = {
        "by": managed.by,
        "reason": reason if isinstance(reason, str) and reason.strip() else None,
        "link": {"url": link.url, "label": link.label} if isinstance(link, ManagedLink) else None,
        "custom": _custom(managed, row),
    }
    return {"managed": {key: value for key, value in told.items() if value is not None}}


def _custom(managed: object, row: Any) -> dict[str, Any] | None:
    """The app's own keys, unless they would fail the whole answer."""
    try:
        custom = getattr(managed, "custom", None)
        sent = json.loads(json.dumps(custom, cls=DjangoJSONEncoder, allow_nan=False))
        if sent is not None and not isinstance(sent, dict):
            raise TypeError
    except Exception as error:
        _warn("The custom keys of who manages %s %r are left out: %s.", row, error)
        return None
    return sent


def _warn(message: str, row: Any, error: Exception) -> None:
    _logger.warning(message, type(row).__name__, str(row.pk), type_names(error))


__all__ = ["managed_entry"]
