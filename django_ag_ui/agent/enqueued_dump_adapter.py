from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from ag_ui.core import Message
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.types.delivery import Delivery


@dataclass
class EnqueuedDumpAdapter(OutcomeAGUIAdapter):
    """Dumps a marked history with a ``Delivery`` on each message that a tool enqueued."""

    @staticmethod
    def _dump_request_parts(msg: ModelRequest, **kwargs: Any) -> list[Message]:
        return _dumped(msg, AGUIAdapter._dump_request_parts, kwargs)

    @staticmethod
    def _dump_response_parts(msg: ModelResponse, **kwargs: Any) -> list[Message]:
        return _dumped(msg, OutcomeAGUIAdapter._dump_response_parts, kwargs)


def _dumped(
    message: ModelMessage, dump: Callable[..., list[Message]], kwargs: dict[str, Any]
) -> list[Message]:
    out: list[Message] = []
    for name, parts in enqueued_parts(message):
        dumped = dump(replace(message, parts=parts), **kwargs)
        if name is not None:
            for one in dumped:
                one.metadata = {**(one.metadata or {}), Delivery.KEY: Delivery(name)}
        out += dumped
    return out


__all__ = ["EnqueuedDumpAdapter"]
