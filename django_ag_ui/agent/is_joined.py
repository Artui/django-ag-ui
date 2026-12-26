from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from ag_ui.core import UserMessage
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.types.unsaved_run import UnsavedRun


def is_joined(
    prompt: UserMessage, history: Sequence[ModelMessage], later: Sequence[UnsavedRun]
) -> bool:
    """Whether the first request of the ``later`` runs holds ``prompt`` ahead of their own."""
    ids = {run.run_id for run in later}
    first = next((message for message in history if message.run_id in ids), None)
    if first is None:
        return False
    dumped = [m for m in OutcomeAGUIAdapter.dump_messages([first]) if isinstance(m, UserMessage)]
    own = Counter(_text(one) for run in later for one in run.prompts)
    return _text(prompt) in Counter(_text(one) for one in dumped) - own


def _text(prompt: UserMessage) -> str:
    return said_prompts(prompt)[0].text


__all__ = ["is_joined"]
