from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.agent.types.sent_prompt import SentPrompt


@dataclass
class EnqueuedDumpAdapter(OutcomeAGUIAdapter):
    """Dumps a marked history with a ``Delivery`` on each message that a tool enqueued."""

    @staticmethod
    def _dump_request_parts(msg: ModelRequest, **kwargs: Any) -> list[Message]:
        if ClientPrompt.KEY not in (msg.metadata or {}):
            return _dumped(msg, AGUIAdapter._dump_request_parts, kwargs)
        sent = {id(part): SentPrompt(prompt) for part, prompt in client_prompts_of(msg)}

        def dump(request: ModelRequest, **options: Any) -> list[Message]:
            out: list[Message] = []
            for part in request.parts:
                dumped = AGUIAdapter._dump_request_parts(replace(request, parts=[part]), **options)
                for one in dumped:
                    if id(part) in sent and isinstance(one, UserMessage):
                        one.metadata = {**(one.metadata or {}), SentPrompt.KEY: sent[id(part)]}
                out += dumped
            return out

        return _dumped(msg, dump, kwargs)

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
                held = {k: v for k, v in (one.metadata or {}).items() if k != SentPrompt.KEY}
                one.metadata = {**held, Delivery.KEY: Delivery(name)}
        out += dumped
    return out


__all__ = ["EnqueuedDumpAdapter"]
