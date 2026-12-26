from __future__ import annotations

from dataclasses import replace

from pydantic_ai.messages import ModelMessage, UserPromptPart
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY


def client_prompts_of(message: ModelMessage) -> list[tuple[UserPromptPart, ClientPrompt | None]]:
    parts = [part for part in message.parts if isinstance(part, UserPromptPart)]
    marks = message.metadata or {}
    if ClientPrompt.KEY not in marks:
        return list(zip(parts, _unrecorded(message, parts), strict=True))
    left = [ClientPrompt(**one) for one in marks[ClientPrompt.KEY]]
    said = [ClientPrompt.of(part) for part in parts]
    name = get_ui_message_id(message)
    found: dict[int, ClientPrompt] = {}
    for alike in (_same, _reads_the_same, _shows_the_same):
        for at in reversed(range(len(parts))):
            fits = [held for held in left if alike(said[at], held)]
            if at not in found and fits:
                # A compaction can keep one of two that read the same: the one it is named for.
                found[at] = next((held for held in fits if held.id == name), fits[-1])
                left.remove(found[at])
    if left:
        rest = [at for at in range(len(parts)) if at not in found]
        found.update({at: replace(said[at], files=[]) for at in rest})
        found.update(zip(reversed(rest), reversed(left), strict=False))
    return [(part, found.get(at)) for at, part in enumerate(parts)]


def _unrecorded(message: ModelMessage, parts: list[UserPromptPart]) -> list[ClientPrompt]:
    """What a request with no record tells: its marks are its last prompt's."""
    marks = message.metadata or {}
    said = [replace(ClientPrompt.of(part), files=[]) for part in parts]
    if said and (name := get_ui_message_id(message)):
        files, metadata = marks.get(CLIENT_FILES_KEY) or [], marks.get(CLIENT_METADATA_KEY)
        said[-1] = ClientPrompt(name, said[-1].text, files, metadata)
    return said


def _same(said: ClientPrompt, held: ClientPrompt) -> bool:
    return (said.text, said.files) == (held.text, held.files)


def _reads_the_same(said: ClientPrompt, held: ClientPrompt) -> bool:
    return said.text == held.text


def _shows_the_same(said: ClientPrompt, held: ClientPrompt) -> bool:
    return bool(said.files) and said.files == held.files


__all__ = ["client_prompts_of"]
