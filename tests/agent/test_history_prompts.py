from __future__ import annotations

from hashlib import sha256

from pydantic_ai.messages import (
    ImageUrl,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    UserPromptPart,
)

from django_ag_ui.agent.history_prompts import history_prompts
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.types.said_prompt import SaidPrompt


def _copy(text: str) -> UserPromptPart:
    mark = "pydantic-ai-harness.compaction.kept-user-message.v1"
    return UserPromptPart([TextContent(text, metadata=mark)])


def _said(*parts: UserPromptPart) -> list[SaidPrompt]:
    history: list[ModelMessage] = [
        ModelRequest(parts=list(parts)),
        ModelResponse(parts=[TextPart("ok")]),
    ]
    return list(history_prompts(history, OutcomeAGUIAdapter.dump_messages(history)).values())


def test_only_the_longest_copies_may_have_been_shortened() -> None:
    said = _said(_copy("abc[...]"), _copy("a[...]"), UserPromptPart("abc[...]"))

    assert [(one.text, one.shortened) for one in said] == [
        ("abc[...]", True),
        ("a[...]", False),
        ("abc[...]", False),
    ]


def test_a_prompts_files_are_told_by_address() -> None:
    url = "https://example.com/a.png"

    said = _said(UserPromptPart(["look", ImageUrl(url)]), UserPromptPart("look"))

    named = sha256(url.encode()).hexdigest()
    assert [one.files for one in said] == [frozenset({named}), frozenset()]


def test_a_dump_that_lacks_a_prompt_says_nothing_of_any() -> None:
    history: list[ModelMessage] = [ModelRequest(parts=[UserPromptPart("one")])]

    assert history_prompts(history, []) == {}
