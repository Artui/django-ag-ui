from __future__ import annotations

import base64
from collections.abc import Sequence
from hashlib import sha256
from typing import Any

import pytest
from ag_ui.core import ActivityMessage, AssistantMessage, Message, UserMessage
from pydantic_ai.messages import (
    BinaryContent,
    ImageUrl,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.ui._utils import set_ui_message_id
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.to_changed_files import to_changed_files
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

_A = BinaryContent(b"a", media_type="image/png")
_B = BinaryContent(b"b", media_type="image/png")
_LINK = ImageUrl("https://example.com/a.png")


def _name(file: BinaryContent | ImageUrl) -> str:
    return sha256(file.url.encode() if isinstance(file, ImageUrl) else file.data).hexdigest()


def _request(*prompts: list[Any], sent: Sequence[Any], name: str = "u1") -> ModelRequest:
    """A request holding ``prompts``, the last under ``name``, whose client ``sent`` the files."""
    request = ModelRequest(parts=[UserPromptPart(prompt) for prompt in prompts])
    set_ui_message_id(request, name)
    request.metadata = {**(request.metadata or {}), "sent": [_name(file) for file in sent]}
    return request


def _shown(text: str, *files: BinaryContent, **fields: Any) -> UserMessage:
    sources = [
        {"type": "data", "value": base64.b64encode(file.data).decode(), "mimeType": "image/png"}
        for file in files
    ]
    images = [{"type": "image", "source": source} for source in sources]
    content = [{"type": "text", "text": text}, *images]
    return UserMessage.model_validate({"id": "u1", "role": "user", "content": content, **fields})


def _to_changed_files(
    thread: Sequence[Message], *history: ModelMessage, posted: Sequence[Message] = ()
) -> list[Message]:
    return to_changed_files(
        thread,
        history,
        posted=posted,
        sent=lambda message: (message.metadata or {}).get("sent", ()),
        dump=AGUIAdapter.dump_messages,
    )


def _contents(messages: Sequence[Message]) -> list[Any]:
    return [
        UserMessage.model_dump(message)["content"]
        for message in messages
        if isinstance(message, UserMessage)
    ]


def test_a_prompt_shows_the_file_the_history_holds_under_its_id() -> None:
    read = _to_changed_files([_shown("one", _B)], _request(["one", _A], sent=[_A]))

    assert _contents(read) == _contents([_shown("one", _A)])


def test_what_followed_the_prompt_with_the_other_file_is_dropped() -> None:
    before, after = (AssistantMessage(id=name, role="assistant", content=name) for name in "xy")

    read = _to_changed_files([before, _shown("one", _B), after], _request(["one", _A], sent=[_A]))

    assert [message.id for message in read] == ["x", "u1"]


@pytest.mark.parametrize(
    "request_",
    [
        pytest.param(_request(["one"], sent=[_A]), id="a-file-a-host-took-out"),
        pytest.param(_request(["one", _A, _LINK], sent=[_A]), id="a-link-a-host-added"),
        pytest.param(_request(["one", _A], sent=[]), id="a-file-nothing-tells-the-sender-of"),
        pytest.param(_request(["ONE", _A], sent=[_A]), id="a-text-a-host-changed"),
        pytest.param(_request(["one", _A], sent=[_A], name="u2"), id="another-prompt"),
        pytest.param(ModelResponse(parts=[TextPart("one")]), id="an-answer"),
    ],
)
def test_a_prompt_the_history_does_not_hold_as_sent_stays(request_: ModelMessage) -> None:
    stored = _shown("one", _B)

    assert _to_changed_files([stored], request_) == [stored]


def test_a_prompt_with_the_same_files_stays_as_it_is_stored() -> None:
    stored = _shown("one", _A, metadata={"kept": True})

    assert _to_changed_files([stored], _request(["one", _A], sent=[_A])) == [stored]


def test_a_prompt_the_history_holds_again_without_its_id_stays() -> None:
    first = _request(["one", _A], sent=[_A])
    # The server added a file of its own to the prompt that was sent again.
    beside = _request(["one", _B, _LINK], ["two"], sent=[_B], name="u2")
    stored = _shown("one", _B)

    assert _to_changed_files([stored], first, beside) == [stored]


@pytest.mark.parametrize("again", [["two", _B], ["one"]], ids=["another-text", "other-files"])
def test_another_prompt_beside_a_new_one_is_not_the_stored_one(again: list[Any]) -> None:
    first = _request(["one", _A], sent=[_A])
    beside = _request(again, ["three"], sent=[_B] if _B in again else [], name="u2")

    read = _to_changed_files([_shown("one", _B)], first, beside)

    assert _contents(read) == _contents([_shown("one", _A)])


def test_a_prompt_posted_again_as_the_thread_shows_it_stays() -> None:
    stored = _shown("one", _B)
    first = _request(["one", _A], sent=[_A])

    assert _to_changed_files([stored], first, posted=[stored]) == [stored]
    assert _to_changed_files([stored], first, posted=[_shown("one", _A)]) != [stored]


def test_what_a_tool_sent_under_the_same_id_stays() -> None:
    messages = [{"id": name, "role": "user", "content": "one"} for name in ("x", "y")]
    delivery = ActivityMessage(
        id="u1",
        role="activity",
        activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE,
        content={"messages": messages},
    )

    assert _to_changed_files([delivery], _request(["one", _A], sent=[_A])) == [delivery]


def test_another_prompt_that_shows_the_same_image_is_not_the_stored_one() -> None:
    first, other = _request([_A], sent=[_A]), _request([_B], sent=[_B], name="u2")
    stored = _shown("", _B)

    read = _to_changed_files([stored], first, other)

    assert _contents(read) == [_contents([_shown("", _A)])[0][1:]]


def test_a_prompt_sent_with_the_result_of_a_call_shows_its_file() -> None:
    request = _request(["one", _A], sent=[_A])
    request.parts = [ToolReturnPart("look", "ok", tool_call_id="c1"), *request.parts]

    read = _to_changed_files([_shown("one", _B)], request)

    assert _contents(read) == _contents([_shown("one", _A)])


def test_the_files_of_a_prompt_posted_ahead_of_another_do_not_hide_the_last_ones() -> None:
    history = _request(["zero", _B], ["one", _A], sent=[_B, _A])

    read = _to_changed_files([_shown("one", _B)], history)

    assert _contents(read) == _contents([_shown("one", _A)])
