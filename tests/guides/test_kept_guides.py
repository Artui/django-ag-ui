from __future__ import annotations

from typing import Any

from pydantic_ai.messages import (
    CapabilityLoadDeltaPart,
    CompactionPart,
    LoadCapabilityCallPart,
    LoadCapabilityReturnPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from django_ag_ui.agent.kept_guides import kept_guides

_GUIDES = ("tips", "agenda-tips")


def _typed(name: str, call_id: str) -> list[ModelMessage]:
    return [
        ModelResponse(parts=[LoadCapabilityCallPart(args={"id": name}, tool_call_id=call_id)]),
        ModelRequest(
            parts=[LoadCapabilityReturnPart(content={"message": "loaded"}, tool_call_id=call_id)]
        ),
    ]


def _plain(args: Any, content: Any, call_id: str = "c1") -> list[ModelMessage]:
    call = ToolCallPart(tool_name="load_capability", args=args, tool_call_id=call_id)
    back = ToolReturnPart(tool_name="load_capability", content=content, tool_call_id=call_id)
    return [ModelResponse(parts=[call]), ModelRequest(parts=[back])]


def test_typed_load_pairs_from_a_server_history_are_kept_once_in_order() -> None:
    history = [*_typed("agenda-tips", "c1"), *_typed("tips", "c2"), *_typed("tips", "c3")]
    assert kept_guides(history, _GUIDES) == ("agenda-tips", "tips")


def test_a_load_before_the_last_compaction_is_not_kept() -> None:
    compacted = ModelResponse(parts=[CompactionPart(content="summary")])
    history = [*_typed("agenda-tips", "c1"), compacted, *_typed("tips", "c2")]
    assert kept_guides(history, _GUIDES) == ("tips",)


def test_a_load_recorded_again_after_a_compaction_is_kept() -> None:
    note = ModelRequest(parts=[CompactionPart(content="3 left out.", kind="truncation")])
    again = ModelRequest(
        parts=[CapabilityLoadDeltaPart(loaded=["agenda-tips"]), CapabilityLoadDeltaPart(loaded=[])]
    )
    history = [*_typed("agenda-tips", "c1"), note, again, *_typed("tips", "c2")]
    assert kept_guides(history, _GUIDES) == ("agenda-tips", "tips")


def test_a_recorded_load_of_something_other_than_a_guide_or_twice_is_not_kept() -> None:
    again = ModelRequest(parts=[CapabilityLoadDeltaPart(loaded=["tips", "summarize", "tips"])])
    assert kept_guides([again, *_typed("tips", "c1")], _GUIDES) == ("tips",)


def test_a_wire_load_counts_by_its_object_result() -> None:
    assert kept_guides(_plain('{"id": "tips"}', '{"message": "x"}'), _GUIDES) == ("tips",)
    assert kept_guides(_plain({"id": "tips"}, {"message": "x"}), _GUIDES) == ("tips",)


def test_a_refused_or_unreadable_load_is_not_kept() -> None:
    assert kept_guides(_plain('{"id": "tips"}', "No capability found"), _GUIDES) == ()
    assert kept_guides(_plain('{"id": "tips"}', '["not", "an object"]'), _GUIDES) == ()
    assert kept_guides(_plain("{not json", '{"message": "x"}'), _GUIDES) == ()
    assert kept_guides(_plain('{"id": 3}', '{"message": "x"}'), _GUIDES) == ()


def test_a_load_of_something_other_than_a_guide_is_not_kept() -> None:
    assert kept_guides(_plain('{"id": "summarize"}', '{"message": "x"}'), _GUIDES) == ()


def test_a_result_without_its_call_and_other_tools_are_ignored() -> None:
    other = ToolCallPart(tool_name="search", args='{"id": "tips"}', tool_call_id="c9")
    orphan = ToolReturnPart(tool_name="load_capability", content={}, tool_call_id="c8")
    history = [
        ModelRequest(parts=[UserPromptPart(content="hi")]),
        ModelResponse(parts=[other]),
        ModelRequest(parts=[orphan]),
    ]
    assert kept_guides(history, _GUIDES) == ()


def test_another_tools_call_or_result_sharing_a_load_id_is_ignored() -> None:
    load, loaded = _plain('{"id": "tips"}', '{"message": "x"}', "c1")
    other = ToolCallPart(tool_name="search", args='{"id": "agenda-tips"}', tool_call_id="c1")
    pending = _plain('{"id": "agenda-tips"}', "unused", "c2")[0]
    other_back = ToolReturnPart(tool_name="search", content={}, tool_call_id="c2")
    history = [
        load,
        ModelResponse(parts=[other]),
        loaded,
        pending,
        ModelRequest(parts=[other_back]),
    ]
    assert kept_guides(history, _GUIDES) == ("tips",)
