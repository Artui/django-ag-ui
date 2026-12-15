from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import ActivityMessage, AssistantMessage, Message, ToolMessage, UserMessage
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

_PDF_B64 = "JVBERi0xLjQgZmFrZQ=="


def _text_part() -> dict[str, Any]:
    return {"type": "text", "text": "here is the file"}


def _document_part() -> dict[str, Any]:
    return {
        "type": "document",
        "source": {"type": "data", "value": _PDF_B64, "mimeType": "application/pdf"},
    }


def _url_image_part() -> dict[str, Any]:
    return {"type": "image", "source": {"type": "url", "value": "https://example.test/x.png"}}


def _user(content: Any, **extra: Any) -> UserMessage:
    return UserMessage.model_validate({"id": "m1", "role": "user", "content": content, **extra})


def test_an_empty_message_list_stays_empty() -> None:
    assert strip_binary_content([]) == []


def test_a_string_content_message_is_passed_through_untouched() -> None:
    # The common case the change must not disturb: the composer posts string content.
    message = _user("what is in the file?")

    (kept,) = strip_binary_content([message])

    assert kept is message


def test_every_message_role_survives_a_strip() -> None:
    messages: list[Message] = [
        _user("hi"),
        AssistantMessage(id="a1", role="assistant", content="hello"),
        ToolMessage(id="t1", role="tool", content="Attached below: report.pdf", tool_call_id="c1"),
    ]

    assert strip_binary_content(messages) == messages


def test_a_message_of_text_parts_only_is_returned_unchanged() -> None:
    message = _user([_text_part()])

    (kept,) = strip_binary_content([message])

    assert kept is message


def test_a_mixed_message_keeps_its_text_and_loses_its_bytes() -> None:
    message = _user([_text_part(), _document_part()])

    (kept,) = strip_binary_content([message])

    assert [part.type for part in kept.content] == ["text"]
    assert _PDF_B64 not in kept.model_dump_json()


def test_a_message_that_is_only_bytes_is_dropped_entirely() -> None:
    # The shape read_attachment's ToolReturn serialises into: a user message with the document only.
    assert strip_binary_content([_user([_document_part()])]) == []


def test_a_url_referenced_part_is_a_reference_and_is_kept() -> None:
    # Dropping it would lose information and save no storage; the row holds only a pointer.
    message = _user([_url_image_part()])

    (kept,) = strip_binary_content([message])

    assert kept is message


def test_a_part_naming_a_provider_file_is_a_reference_and_is_kept() -> None:
    # The third kind of source: a handle a model provider issued for bytes it already holds.
    message = _user(
        [
            {
                "type": "document",
                "source": {"type": "file", "value": "file-abc123", "provider": "openai"},
            }
        ]
    )

    (kept,) = strip_binary_content([message])

    assert kept is message


def test_ids_and_the_attachments_extra_survive_the_strip() -> None:
    """The guard on the whole change."""
    attachments = [{"id": "a1", "name": "report.pdf", "mime": "application/pdf", "size": 2300}]
    message = _user([_text_part(), _document_part()], attachments=attachments)

    (kept,) = strip_binary_content([message])

    assert kept.id == "m1"
    assert kept.model_extra == {"attachments": attachments}
    assert kept.model_dump(by_alias=True)["attachments"] == attachments


def test_attachment_refs_in_metadata_survive_the_strip() -> None:
    """The same guard for the carrier the web component moved the refs to."""
    metadata = {"attachments": [{"id": "a1", "name": "report.pdf"}]}
    message = _user([_text_part(), _document_part()], metadata=metadata)

    (kept,) = strip_binary_content([message])

    assert kept.id == "m1"
    assert kept.model_dump(by_alias=True)["metadata"] == metadata


def test_only_the_emptied_message_is_dropped_from_a_thread() -> None:
    kept_before = _user("what is in the file?")
    tool_note = ToolMessage(
        id="t1",
        role="tool",
        content="Attached below: report.pdf",
        tool_call_id="c1",
    )

    stripped = strip_binary_content([kept_before, tool_note, _user([_document_part()])])

    assert stripped == [kept_before, tool_note]


def _delivery(*entries: Any, kind: str = ENQUEUED_MESSAGES_ACTIVITY_TYPE) -> ActivityMessage:
    return ActivityMessage.model_validate(
        {
            "id": "q1",
            "role": "activity",
            "activityType": kind,
            "content": {"messages": list(entries)},
        }
    )


def _queued(content: Any, id: str = "e1") -> dict[str, Any]:
    return {"id": id, "role": "user", "content": content}


def test_a_delivery_keeps_its_text_and_loses_its_bytes() -> None:
    (kept,) = strip_binary_content([_delivery(_queued([_text_part(), _document_part()]))])

    assert kept.content == {"messages": [_queued([_text_part()])]}
    assert _PDF_B64 not in kept.model_dump_json()


def test_a_delivery_does_not_change_the_activity_it_was_given() -> None:
    activity = _delivery(_queued([_text_part(), _document_part()]))

    strip_binary_content([activity])

    assert _PDF_B64 in activity.model_dump_json()


def test_a_delivered_message_of_only_bytes_is_dropped_and_its_neighbours_kept() -> None:
    activity = _delivery(_queued([_document_part()], "e1"), _queued("a note", "e2"))

    (kept,) = strip_binary_content([activity])

    assert kept.content == {"messages": [_queued("a note", "e2")]}


def test_a_delivery_of_only_bytes_is_dropped_whole() -> None:
    assert strip_binary_content([_delivery(_queued([_document_part()]))]) == []


def test_a_delivery_of_text_and_urls_is_passed_through_untouched() -> None:
    activity = _delivery(_queued("plain"), _queued([_text_part(), _url_image_part()], "e2"))

    (kept,) = strip_binary_content([activity])

    assert kept is activity


@pytest.mark.parametrize(
    "messages", [None, "text", [], ["a string"], [{"id": "e1"}], [{"content": 1}]]
)
def test_a_delivery_of_another_shape_is_passed_through_untouched(messages: Any) -> None:
    activity = ActivityMessage(
        id="q1",
        role="activity",
        activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE,
        content={"messages": messages},
    )

    (kept,) = strip_binary_content([activity])

    assert kept is activity


def test_a_delivery_with_a_part_that_is_not_an_object_keeps_that_part() -> None:
    (kept,) = strip_binary_content([_delivery(_queued(["stray", {"type": "image", "source": 1}]))])

    assert kept.content == {"messages": [_queued(["stray", {"type": "image", "source": 1}])]}


def test_an_activity_of_another_type_keeps_its_bytes() -> None:
    activity = _delivery(_queued([_document_part()]), kind="mcp-apps")

    (kept,) = strip_binary_content([activity])

    assert kept is activity


def test_a_stripped_delivery_loads_as_the_text_that_was_queued() -> None:
    stripped = strip_binary_content([_delivery(_queued([_text_part(), _document_part()]))])

    (request,) = AGUIAdapter.load_messages(stripped)

    assert [part.content for part in request.parts] == ["here is the file"]
