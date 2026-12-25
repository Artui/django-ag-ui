from __future__ import annotations

from pydantic_ai.messages import ModelMessage, UserPromptPart
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY


def client_prompts_of(message: ModelMessage) -> list[tuple[UserPromptPart, ClientPrompt | None]]:
    """Each prompt in ``message`` and the posted one it holds, ``None`` if the server added it."""
    parts = [
        part
        for name, group in enqueued_parts(message)
        for part in group
        if name is None and isinstance(part, UserPromptPart)
    ]
    marks = message.metadata or {}
    if ClientPrompt.KEY not in marks:
        return list(zip(parts, _unrecorded(message, parts), strict=True))
    left = [ClientPrompt(**one) for one in marks[ClientPrompt.KEY]]
    said = [ClientPrompt.of(part) for part in parts]
    found: list[ClientPrompt | None] = [None] * len(parts)
    for alike in (_same, _reads_the_same):
        for at, one in enumerate(said):
            prompt = next((held for held in left if alike(one, held)), None)
            if found[at] is None and prompt is not None:
                found[at] = prompt
                left.remove(prompt)
    if left:
        rest = [at for at in range(len(parts)) if found[at] is None]
        paired = dict(zip(reversed(rest), reversed(left), strict=False))
        for at in rest:
            found[at] = paired.get(at, said[at])
    return list(zip(parts, found, strict=True))


def _unrecorded(message: ModelMessage, parts: list[UserPromptPart]) -> list[ClientPrompt]:
    """What a request from before the record, or a host's own, tells: its marks are the last's."""
    marks = message.metadata or {}
    said = [ClientPrompt.of(part) for part in parts]
    if said and (name := get_ui_message_id(message)):
        files, metadata = marks.get(CLIENT_FILES_KEY) or [], marks.get(CLIENT_METADATA_KEY)
        said[-1] = ClientPrompt(name, said[-1].text, files, metadata)
    return said


def _same(said: ClientPrompt, held: ClientPrompt) -> bool:
    return (said.text, said.files) == (held.text, held.files)


def _reads_the_same(said: ClientPrompt, held: ClientPrompt) -> bool:
    return said.text == held.text


__all__ = ["client_prompts_of"]
