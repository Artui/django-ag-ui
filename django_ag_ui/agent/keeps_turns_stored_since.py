from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import Message, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.agent.types.unsaved_run import UnsavedRun


def keeps_turns_stored_since(
    row: Sequence[Message],
    listed: Sequence[ThreadPrompt],
    before: Collection[str],
    killed: Sequence[UnsavedRun],
) -> bool:
    """Whether the ``killed`` runs only add to ``row``, and the new turn cuts nothing it holds."""
    named = [prompt.id for prompt in listed]
    stored = [message.id for message in row if isinstance(message, UserMessage)]
    own = {prompt.id for run in killed[-1:] for prompt in run.prompts if prompt.id not in stored}
    shared = [name for name in stored if name in named]
    return (
        bool(own.intersection(named[-1:]))
        and all(run.prompts for run in killed)
        and not any(prompt.id in stored for run in killed[:-1] for prompt in run.prompts)
        and stored[: len(shared)] == shared
        and all(name in before or name in own for name in named)
    )


__all__ = ["keeps_turns_stored_since"]
