from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

from django.http import HttpRequest
from django_spec_agents.utils import sync_answer, who_manages

from django_ag_ui.agent.type_names import type_names

_logger = logging.getLogger(__name__)


def managed_entry(policy: object, request: HttpRequest, row: Any) -> dict[str, dict[str, str]]:
    hook = getattr(policy, "managed", None)
    if not callable(hook):
        return {}
    # ``who_manages`` leaves the coroutine of an ``async def`` hook un-awaited: close it here.
    asked = SimpleNamespace(managed=lambda *about: sync_answer(hook(*about)))
    try:
        managed = who_manages(asked, request, row)
    except Exception as error:
        _logger.warning(
            "Who manages %s %r is unknown: %s.",
            type(row).__name__,
            str(row.pk),
            type_names(error),
        )
        return {}
    return {"managed": {"by": managed.by}} if managed and managed.by.strip() else {}


__all__ = ["managed_entry"]
