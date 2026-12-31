from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace

from pydantic_ai.messages import ModelRequest, ModelRequestPart
from pydantic_ai.ui._utils import set_ui_message_id

from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY


def with_client_marks(
    request: ModelRequest, parts: Sequence[ModelRequestPart], held: Sequence[ClientPrompt]
) -> ModelRequest:
    """``request`` with only ``parts``, marked with the prompts they ``held``."""
    drop = (ClientPrompt.KEY, CLIENT_FILES_KEY, CLIENT_METADATA_KEY, "__pydantic_ai__")
    marks = {k: v for k, v in (request.metadata or {}).items() if k not in drop}
    if held:
        marks |= {
            ClientPrompt.KEY: [asdict(prompt) for prompt in held],
            CLIENT_FILES_KEY: held[-1].files,
        }
        if held[-1].metadata is not None:
            marks[CLIENT_METADATA_KEY] = held[-1].metadata
    one = replace(request, parts=[*parts], metadata=marks)
    if held and held[-1].id:
        set_ui_message_id(one, held[-1].id)
    return one


__all__ = ["with_client_marks"]
