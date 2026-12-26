from __future__ import annotations

from hashlib import sha256

import pytest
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
from django_ag_ui.agent.is_copied_prompt import is_copied_prompt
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


_STORED = SaidPrompt("u1", "a long question", frozenset({"a"}))


@pytest.mark.parametrize(
    ("said", "copied"),
    [
        (SaidPrompt("f", "a long question", frozenset({"a"})), True),
        (SaidPrompt("f", "a long question", frozenset({"b"})), False),
        (SaidPrompt("f", "a long question", frozenset()), False),
        (SaidPrompt("f", "a long question"), True),
        (SaidPrompt("f", "a long[...]", frozenset({"a"})), True),
        (SaidPrompt("f", "a long[...]", frozenset({"b"})), False),
        (SaidPrompt("f", "a long[...]", frozenset({"a"}), shortened=False), False),
        (SaidPrompt("f", "a long", frozenset({"a"})), False),
        (SaidPrompt("f", "[...]", frozenset({"a"})), False),
        (SaidPrompt("f", "a short[...]", frozenset({"a"})), False),
    ],
)
def test_a_copy_has_the_files_and_the_text_or_its_start(said: SaidPrompt, copied: bool) -> None:
    assert is_copied_prompt(said, _STORED) is copied
