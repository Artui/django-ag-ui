from __future__ import annotations

from collections.abc import Collection, Iterator, Sequence

from ag_ui.core import UserMessage
from pydantic_ai.messages import ModelMessage, ModelRequest

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt

_NO_TEXT = ThreadPrompt.of(UserMessage(id="", content="")).text


def with_file_prompts(
    logged: Sequence[UserMessage], sent: Sequence[ThreadPrompt], snapshot: Sequence[ModelMessage]
) -> tuple[UserMessage, ...]:
    """``logged`` with the files it lacks and ``snapshot`` has, and each prompt of files alone."""
    listed = {prompt.id: prompt for prompt in sent}
    held = {m.id: m for m in _held(snapshot, listed) if all(listed[m.id].likeness(m))}
    cut = [m.id for m in logged if m.id in listed and not all(listed[m.id].likeness(m))]
    out = [_with_content_of(held.get(m.id) if m.id in cut else None, m) for m in logged]
    places = {prompt.id: at for at, prompt in enumerate(out)}
    end = len(out)
    for prompt in reversed(sent):
        if prompt.id in places:
            end = places[prompt.id]
        elif prompt.files and prompt.text == _NO_TEXT:
            out.insert(end, held.get(prompt.id) or UserMessage(id=prompt.id, content=[]))
    return tuple(out)


def _held(snapshot: Sequence[ModelMessage], names: Collection[str]) -> Iterator[UserMessage]:
    """The prompts of ``names`` that ``snapshot`` holds, each apart from what it was joined to."""
    for message in snapshot:
        for part, prompt in client_prompts_of(message):
            if prompt is None or prompt.id not in names:
                continue
            for dumped in OutcomeAGUIAdapter.dump_messages([ModelRequest(parts=[part])]):
                yield UserMessage.model_validate(
                    {**dumped.model_dump(), "id": prompt.id, "metadata": prompt.metadata}
                )


def _with_content_of(whole: UserMessage | None, logged: UserMessage) -> UserMessage:
    return logged if whole is None else logged.model_copy(update={"content": whole.content})


__all__ = ["with_file_prompts"]
