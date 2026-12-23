from __future__ import annotations


def subagent_run_id(delegation_id: str) -> str:
    """The ``subagentRunId`` naming the child run that ``delegation_id`` spawned."""
    return f"subagent-{delegation_id}"


__all__ = ["subagent_run_id"]
