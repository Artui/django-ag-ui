from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ag_ui.core import ToolMessage
from pydantic import ValidationError

from django_ag_ui.persistence.types.run_stop import RunStop
from django_ag_ui.persistence.types.stop_post import StopPost

_STOPPED = (
    "'stopped' needs a 'run_id' and the 'reason' 'round-limit'; a 'limit' is a whole number above 0"
)
_RESULTS = "'results' is a list of tool messages with text content, one for each call"


def read_stop_post(body: Mapping[str, Any]) -> StopPost | str:
    """The stop a ``PATCH`` body states, or what is wrong with it."""
    if "title" in body:
        return "send 'title' and 'stopped' in separate requests"
    stop, run_id = RunStop.of(body["stopped"]), None
    if stop is not None:
        run_id = body["stopped"].get("run_id")
    if stop is None or not isinstance(run_id, str):
        return _STOPPED
    results = _results(body.get("results", []))
    return _RESULTS if results is None else StopPost(run_id, stop, results)


def _results(raw: Any) -> tuple[ToolMessage, ...] | None:
    """``raw`` as tool messages, less the metadata, where the server keeps marks of its own."""
    if not isinstance(raw, list):
        return None
    try:
        posted = [ToolMessage.model_validate(one) for one in raw]
    except ValidationError:
        return None
    if len({one.tool_call_id for one in posted}) < len(posted):
        return None
    if not all(isinstance(one.content, str) for one in posted):
        return None
    kept = {"id", "role", "tool_call_id", "content", "error"}
    return tuple(ToolMessage.model_validate(one.model_dump(include=kept)) for one in posted)


__all__ = ["read_stop_post"]
