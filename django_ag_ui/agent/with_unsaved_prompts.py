from __future__ import annotations

from collections.abc import Collection, Sequence

from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.ui._utils import get_ui_message_id, set_ui_message_id

from django_ag_ui.agent.types.unsaved_run import UnsavedRun


def with_unsaved_prompts(
    history: Sequence[ModelMessage], runs: Sequence[UnsavedRun], *, resubmitted: Collection[str]
) -> list[ModelMessage]:
    out = list(history)
    kept = {get_ui_message_id(message) for message in history}
    since: set[str] = set()
    asked: set[str] = set()
    for run in reversed(runs):
        since.add(run.run_id)
        lost = [
            p.id
            for p in run.prompts
            if p.content != [] and p.id not in kept and p.id not in resubmitted
        ]
        asked.update(prompt.id for prompt in run.prompts)
        # A kept copy that was joined to another has its prompt's id, and no longer its run's.
        begun = next(
            (
                index
                for index, held in enumerate(out)
                if held.run_id in since or get_ui_message_id(held) in asked
            ),
            len(out),
        )
        names = [prompt.id for prompt in run.prompts]
        for prompt_id in lost:
            ahead = names[: names.index(prompt_id)]
            stands = [at for at, held in enumerate(out, 1) if get_ui_message_id(held) in ahead]
            at = max((at for at in stands if out[at - 1].run_id == run.run_id), default=begun)
            out.insert(at, _named(prompt_id, run.run_id))
    return out


def _named(prompt_id: str, run_id: str) -> ModelRequest:
    request = ModelRequest(parts=[UserPromptPart(prompt_id)], run_id=run_id)
    set_ui_message_id(request, prompt_id)
    return request


__all__ = ["with_unsaved_prompts"]
