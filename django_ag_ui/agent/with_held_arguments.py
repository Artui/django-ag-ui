from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import ResumeEntry, RunAgentInput
from pydantic_ai.messages import ToolCallPart


def with_held_arguments(
    run_input: RunAgentInput, posted: Sequence[ToolCallPart], held: Sequence[ToolCallPart]
) -> RunAgentInput:
    """``run_input``, whose answers run each ``posted`` call as the one beside it in ``held``."""
    differ = {h.tool_call_id: h for p, h in zip(posted, held, strict=True) if p is not h}
    entries = [_with_arguments(entry, differ) for entry in run_input.resume or ()]
    return run_input.model_copy(update={"resume": entries}) if differ else run_input


def _with_arguments(entry: ResumeEntry, held: dict[str, ToolCallPart]) -> ResumeEntry:
    """``entry`` with the held arguments, unless it edits them itself or is malformed."""
    call = held.get(entry.interrupt_id.removeprefix("int-"))
    payload = entry.payload
    if call is None or not isinstance(payload, dict) or payload.get("editedArgs") is not None:
        return entry
    edited = {**payload, "editedArgs": call.args_as_dict()}
    return entry.model_copy(update={"payload": edited})


__all__ = ["with_held_arguments"]
