from __future__ import annotations

from dataclasses import asdict
from typing import Any

import pytest
from ag_ui.core import AssistantMessage, FunctionCall, Message, ToolCall, ToolMessage, UserMessage
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.with_logged_steps import with_logged_steps


def _call(name: str) -> AssistantMessage:
    call = ToolCall(id=name, function=FunctionCall(name="draw", arguments="{}"))
    return AssistantMessage(id=f"call-{name}", tool_calls=[call])


def _result(name: str) -> ToolMessage:
    return ToolMessage(id=f"result-{name}", tool_call_id=name, content="drawn")


def _told(history: list[ModelMessage]) -> list[list[str]]:
    said = {"tool-call": "call", "tool-return": "result"}
    return [
        [
            part.content
            if isinstance(part, UserPromptPart)
            else f"{said[part.part_kind]} {part.tool_call_id}"
            for part in message.parts
        ]
        for message in history
    ]


def _read(prompts: list[str], metadata: dict[str, Any] | None) -> list[ModelMessage]:
    """A history whose second call the snapshot lost, the first answered beside ``prompts``."""
    answer = ToolReturnPart("draw", "drawn", tool_call_id="a")
    history = [
        ModelResponse(parts=[ToolCallPart("draw", {}, tool_call_id="a")]),
        ModelRequest(
            parts=[answer, *(UserPromptPart(prompt) for prompt in prompts)], metadata=metadata
        ),
    ]
    thread: list[Message] = [_call("a"), _result("a"), _call("b"), _result("b")]
    thread.append(UserMessage(id="u2", content="u2"))
    return with_logged_steps(history, thread, run_id="r1")


def _recorded(prompt: str) -> dict[str, Any]:
    return {
        "__pydantic_ai__": {"ui_message_id": prompt},
        ClientPrompt.KEY: [asdict(ClientPrompt.of(UserPromptPart(prompt), prompt))],
    }


@pytest.mark.parametrize("marks", [{}, {"mark": 1}], ids=["no-other-mark", "a-mark-of-a-host"])
def test_a_lost_step_goes_between_a_result_and_the_prompt_posted_with_it(
    marks: dict[str, Any],
) -> None:
    metadata = {**_recorded("u2"), **marks}

    read = _read(["u2"], metadata)

    assert _told(read) == [["call a"], ["result a"], ["call b"], ["result b"], ["u2"]]
    assert [read[1].metadata, read[-1].metadata] == [marks or None, metadata]


def test_a_prompt_that_no_client_posted_stays_with_the_result() -> None:
    read = _read(["of a host", "u2"], _recorded("u2"))

    assert _told(read)[1:] == [["result a", "of a host"], ["call b"], ["result b"], ["u2"]]


@pytest.mark.parametrize("prompts", [[], ["of a host"]], ids=["alone", "beside-one-of-a-host"])
def test_a_request_without_a_posted_prompt_is_not_split(prompts: list[str]) -> None:
    read = _read(prompts, None)

    assert _told(read) == [["call a"], ["result a", *prompts], ["call b"], ["result b"]]


def test_a_step_that_no_snapshot_holds_is_loaded_with_its_call() -> None:
    read = with_logged_steps([], [], last=[_call("b"), _result("b")], run_id="r1")

    assert _told(read) == [["call b"], ["result b"]]
    assert {message.run_id for message in read} == {"r1"}
