from __future__ import annotations

from ag_ui.core import ResumeEntry, RunAgentInput


def approved_calls(run_input: RunAgentInput) -> set[str]:
    """The calls ``run_input`` approves: every one it answers without plainly denying it."""
    entries = run_input.resume or ()
    return {entry.interrupt_id.removeprefix("int-") for entry in entries if not _denies(entry)}


def _denies(entry: ResumeEntry) -> bool:
    payload = entry.payload
    refused = isinstance(payload, dict) and payload.get("approved") is False
    return entry.status == "cancelled" or refused


__all__ = ["approved_calls"]
