from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from typing import Any

from pydantic_ai.messages import (
    CapabilityLoadDeltaPart,
    LoadCapabilityReturnPart,
    ModelMessage,
    ToolCallPart,
    ToolReturnPart,
    post_compaction_window,
)

_LOAD = "load_capability"


def kept_guides(messages: Sequence[ModelMessage], guides: Collection[str]) -> tuple[str, ...]:
    """The ``guides`` loaded since the last compaction, or recorded again by it as a load delta."""
    calls: dict[str, str] = {}
    loaded: list[str | None] = []
    for message in post_compaction_window(messages):
        for part in message.parts:
            if isinstance(part, ToolCallPart) and part.tool_name == _LOAD:
                name = _named(part)
                if name is not None:
                    calls[part.tool_call_id] = name
            elif isinstance(part, ToolReturnPart) and part.tool_name == _LOAD and _loaded(part):
                loaded.append(calls.get(part.tool_call_id))
            elif isinstance(part, CapabilityLoadDeltaPart):
                loaded.extend(part.loaded)
    return tuple(dict.fromkeys(name for name in loaded if name is not None and name in guides))


def _named(part: ToolCallPart) -> str | None:
    name = part.args_as_dict().get("id")
    return name if isinstance(name, str) else None


def _loaded(part: ToolReturnPart) -> bool:
    # A refused load returns a sentence; a load returns an object, a JSON string once on the wire.
    if isinstance(part, LoadCapabilityReturnPart):
        return True
    content: Any = part.content
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return False
    return isinstance(content, dict)
