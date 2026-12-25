from __future__ import annotations

import json
from collections.abc import Collection, Iterable

from pydantic_ai.messages import ToolCallPart


def unheld_approvals(
    approved: Collection[str], posted: Iterable[ToolCallPart], held: Iterable[ToolCallPart]
) -> list[str]:
    """The ``approved`` calls the server did not hold, or that are ``posted`` as another call."""
    recorded = {call.tool_call_id: _made(call) for call in held}
    changed = {c.tool_call_id for c in posted if _made(c) != recorded.get(c.tool_call_id)}
    return sorted(call for call in approved if call not in recorded or call in changed)


def _made(call: ToolCallPart) -> tuple[str, str]:
    """What ``call`` runs, spelled one way: JSON keeps ``1``, ``1.0`` and ``true`` apart."""
    return call.tool_name, json.dumps(call.args_as_dict(), sort_keys=True)


__all__ = ["unheld_approvals"]
