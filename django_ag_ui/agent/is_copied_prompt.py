from __future__ import annotations

from django_ag_ui.agent.types.said_prompt import SaidPrompt

# How pydantic-ai-harness ends a kept user message that it cut to ``keep_user_messages_max_chars``.
_SHORTENED = "[...]"


def is_copied_prompt(said: SaidPrompt, stored: SaidPrompt) -> bool:
    """Whether ``said`` is the ``stored`` prompt, whole or as a compaction shortened it."""
    if said.files is not None and said.files != stored.files:
        return False
    if said.text == stored.text:
        return True
    start = said.text.removesuffix(_SHORTENED)
    return said.shortened and start not in ("", said.text) and stored.text.startswith(start)


__all__ = ["is_copied_prompt"]
