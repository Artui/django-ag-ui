from __future__ import annotations

from ag_ui.core import AssistantMessage, UserMessage
from pydantic_ai import Agent
from pydantic_ai.messages import (
    CompactionPart,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.test import TestModel
from pydantic_ai.ui._utils import set_ui_message_id

from django_ag_ui.constants import SENT_BY_TOOL_FIELD
from tests.agent.test_agent_session import _events, _RecordingStore, _run_input, _session
from tests.agent.test_split_joined_texts import FILE


def _text(message_id: str, content: str) -> AssistantMessage:
    return AssistantMessage(id=message_id, role="assistant", content=content)


def _user(message_id: str, content: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content=content)


def _prompt(run_id: str, message_id: str) -> ModelRequest:
    request = ModelRequest(parts=[UserPromptPart("hi")], run_id=run_id)
    set_ui_message_id(request, message_id)
    return request


async def test_a_resumed_run_keeps_an_answer_stored_joined_under_its_id() -> None:
    history = [
        ModelRequest.user_text_prompt("hi"),
        ModelResponse(parts=[TextPart(content="B"), FILE, TextPart(content="C")]),
    ]
    stored = [_user("u1", "hi"), _text("X", "B\nC")]
    store = _RecordingStore()
    session = _session(
        Agent(TestModel(custom_output_text="next")),
        _run_input([{"id": "u2", "role": "user", "content": "more?"}]),
        conversation_store=store,
        message_history=history,
        source_messages=stored,
    )

    await _events(session)

    _, conversation = store.saved
    kept = [(m["id"], m.get("content")) for m in conversation.messages[:2]]
    assert kept == [("u1", "hi"), ("X", "B\nC")]


async def test_a_compacted_run_is_not_stored_again_beside_its_joined_answer() -> None:
    summary = CompactionPart(content="SUMMARY", kind="summary")
    history = [
        ModelRequest(parts=[summary]),
        _prompt("r1", "u1"),
        ModelResponse(parts=[TextPart(content="B"), FILE, TextPart(content="C")], run_id="r1"),
    ]
    stored = [_user("u0", "hello"), _text("a0", "one"), _user("u1", "hi"), _text("X", "B\nC")]
    store = _RecordingStore()
    session = _session(
        Agent(TestModel(custom_output_text="next")),
        _run_input([{"id": "u2", "role": "user", "content": "more?"}]),
        conversation_store=store,
        message_history=history,
        source_messages=stored,
    )

    await _events(session)

    _, conversation = store.saved
    assert [m["id"] for m in conversation.messages][:5] == ["u0", "a0", "u1", "X", "u2"]


async def test_a_resumed_run_never_joins_the_models_pieces_into_a_tools_message() -> None:
    history = [
        ModelRequest.user_text_prompt("hi"),
        ModelResponse(parts=[TextPart(content="B"), FILE, TextPart(content="C")]),
    ]
    sent = AssistantMessage(
        id="m1", role="assistant", content="B\nC", metadata={SENT_BY_TOOL_FIELD: True}
    )
    store = _RecordingStore()
    session = _session(
        Agent(TestModel(custom_output_text="next")),
        _run_input([{"id": "u2", "role": "user", "content": "more?"}]),
        conversation_store=store,
        message_history=history,
        source_messages=[_user("u1", "hi"), sent],
    )

    await _events(session)

    _, conversation = store.saved
    stored = [(m["id"], m.get("content")) for m in conversation.messages]
    assert ("m1", "B\nC") in stored
    assert [content for _, content in stored if content in ("B", "C")] == ["B", "C"]
