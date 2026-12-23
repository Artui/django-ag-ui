from __future__ import annotations

from ag_ui.core import AssistantMessage, Message
from pydantic_ai.messages import ModelResponse

from django_ag_ui.agent.stamp_model_id import MODEL_FALLBACK_FIELD, stamp_model_id


def with_dumped_model_id(response: ModelResponse, dumped: list[Message]) -> list[Message]:
    """``dumped``, each assistant message with text stamped with ``response``'s model."""
    fallback = (response.metadata or {}).get(MODEL_FALLBACK_FIELD) is True
    return [
        stamp_model_id(message, response.model_id, fallback=fallback)
        if isinstance(message, AssistantMessage) and message.content is not None
        else message
        for message in dumped
    ]


__all__ = ["with_dumped_model_id"]
