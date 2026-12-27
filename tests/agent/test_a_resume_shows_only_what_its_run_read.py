from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.messages import UserPromptPart

from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _sliding,
    _Thread,
    _thread,
    _user,
)

pytestmark = pytest.mark.django_db(transaction=True)


_IMAGE = {"type": "image", "source": {"type": "data", "value": "YQ==", "mimeType": "image/png"}}


class _AddsAPrompt(AbstractCapability[Any]):
    """The host's own words after the person's, in each request that asks something."""

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        request = request_context.messages[-1]
        texts = [part.content for part in request.parts if isinstance(part, UserPromptPart)]
        if isinstance(request.parts[-1], UserPromptPart) and "Be brief." not in texts:
            request.parts = [*request.parts, UserPromptPart("Be brief.")]
        return request_context


def _said(thread: _Thread) -> list[str]:
    """Each prompt and answer of the thread, without what its tools did."""
    out = []
    for message in thread.row:
        if message["role"] == "user":
            out.append(f"{message['id']}: {message['content']}")
        elif message["role"] == "assistant" and message.get("content"):
            out.append(message["content"])
    return out


async def test_a_turn_of_another_branch_goes_where_the_host_added_a_prompt() -> None:
    thread = await _thread("host", _sliding(), capabilities=[_AddsAPrompt()])
    await thread.turn("m1", fails=True)
    # A post of the whole thread, which resumes no run.
    await thread.turn("m2", posted=[*thread.row, _user("m2", "same")], notes=[])
    await thread.turn("m3", "same", source="m1", notes=[], killed=True)

    await thread.turn("m4", source="m3", notes=[])

    assert _said(thread) == ["m1: m1", "m3: same", "Answer 4.", "m4: m4", "Answer 5."]


@pytest.mark.parametrize("keep", [1, 3])
async def test_an_edited_prompt_does_not_keep_its_old_answer(keep: int) -> None:
    capabilities = [_copying(keep), CompactionThreshold(tokens=15)]
    thread = await _thread("edits", _copying(), capabilities=capabilities)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", notes=[])
    edited = [_user("m3", [_IMAGE])]
    await thread.turn("edit", source="m3", posted=edited, notes=[], killed=True)

    await thread.turn("m4", source="edit", notes=[])

    turns = ["m1: m1", "Answer 1.", "m2: m2", "Answer 2.", f"m3: {[_IMAGE]}", "Answer 4."]
    assert _said(thread) == [*turns, "m4: m4", "Answer 5."]
