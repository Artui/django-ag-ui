from __future__ import annotations

from typing import Any

from ag_ui.core import (
    ActivityDeltaEvent,
    ActivityMessage,
    ActivitySnapshotEvent,
    AssistantMessage,
    FunctionCall,
    ReasoningEndEvent,
    ReasoningMessage,
    ReasoningMessageContentEvent,
    ReasoningStartEvent,
    RunStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCall,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.agent.stamp_outcome import OUTCOME_FIELD, stamp_outcome
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE


def test_empty_transcript_yields_no_messages() -> None:
    assert RunTranscript().messages() == []


def test_completed_text_message_is_reconstructed() -> None:
    transcript = RunTranscript()
    transcript.add(TextMessageStartEvent(message_id="m1", role="assistant"))
    transcript.add(TextMessageContentEvent(message_id="m1", delta="Hello "))
    transcript.add(TextMessageContentEvent(message_id="m1", delta="world"))
    transcript.add(TextMessageEndEvent(message_id="m1"))

    assert transcript.messages() == [
        AssistantMessage(id="m1", role="assistant", content="Hello world"),
    ]


def test_open_text_buffer_is_included_as_partial_text() -> None:
    # The cancel case: deltas streamed, no TEXT_MESSAGE_END.
    transcript = RunTranscript()
    transcript.add(TextMessageStartEvent(message_id="m1", role="assistant"))
    transcript.add(TextMessageContentEvent(message_id="m1", delta="partial ans"))

    (message,) = transcript.messages()
    assert message.content == "partial ans"


def test_started_but_empty_message_is_skipped() -> None:
    transcript = RunTranscript()
    transcript.add(TextMessageStartEvent(message_id="m1", role="assistant"))
    assert transcript.messages() == []


def test_completed_tool_call_and_result_are_reconstructed_in_order() -> None:
    transcript = RunTranscript()
    transcript.add(TextMessageStartEvent(message_id="m1", role="assistant"))
    transcript.add(TextMessageContentEvent(message_id="m1", delta="Doubling."))
    transcript.add(
        ToolCallStartEvent(tool_call_id="c1", tool_call_name="double", parent_message_id="m1"),
    )
    transcript.add(ToolCallArgsEvent(tool_call_id="c1", delta='{"n":'))
    transcript.add(ToolCallArgsEvent(tool_call_id="c1", delta=" 5}"))
    transcript.add(ToolCallEndEvent(tool_call_id="c1"))
    transcript.add(ToolCallResultEvent(message_id="t1", tool_call_id="c1", content="10"))

    assistant, tool = transcript.messages()
    assert isinstance(assistant, AssistantMessage)
    assert assistant.content == "Doubling."
    assert assistant.tool_calls is not None
    (call,) = assistant.tool_calls
    assert call.id == "c1"
    assert call.function.name == "double"
    assert call.function.arguments == '{"n": 5}'
    assert isinstance(tool, ToolMessage)
    assert tool.tool_call_id == "c1"
    assert tool.content == "10"


def test_tool_call_without_parent_message_gets_its_own_message() -> None:
    transcript = RunTranscript()
    transcript.add(ToolCallStartEvent(tool_call_id="c1", tool_call_name="double"))
    transcript.add(ToolCallArgsEvent(tool_call_id="c1", delta="{}"))
    transcript.add(ToolCallEndEvent(tool_call_id="c1"))

    (message,) = transcript.messages()
    assert isinstance(message, AssistantMessage)
    assert message.content is None
    assert message.tool_calls is not None and message.tool_calls[0].id == "c1"


def test_partially_streamed_tool_call_is_dropped() -> None:
    # No TOOL_CALL_END — half a JSON arguments string is not a usable record.
    transcript = RunTranscript()
    transcript.add(ToolCallStartEvent(tool_call_id="c1", tool_call_name="double"))
    transcript.add(ToolCallArgsEvent(tool_call_id="c1", delta='{"n":'))

    assert transcript.messages() == []


def test_unrelated_events_are_ignored() -> None:
    transcript = RunTranscript()
    transcript.add(RunStartedEvent(thread_id="t1", run_id="r1"))
    assert transcript.messages() == []


def test_two_text_messages_stay_separate_and_ordered() -> None:
    transcript = RunTranscript()
    transcript.add(TextMessageStartEvent(message_id="m1", role="assistant"))
    transcript.add(TextMessageContentEvent(message_id="m1", delta="first"))
    transcript.add(TextMessageEndEvent(message_id="m1"))
    transcript.add(TextMessageStartEvent(message_id="m2", role="assistant"))
    transcript.add(TextMessageContentEvent(message_id="m2", delta="second"))

    first, second = transcript.messages()
    assert (first.id, first.content) == ("m1", "first")
    assert (second.id, second.content) == ("m2", "second")


async def test_observe_passes_events_through_unchanged_while_recording() -> None:
    transcript = RunTranscript()
    events = [
        TextMessageStartEvent(message_id="m1", role="assistant"),
        TextMessageContentEvent(message_id="m1", delta="hi"),
    ]

    async def _stream():  # noqa: ANN202
        for event in events:
            yield event

    seen = [event async for event in transcript.observe(_stream())]
    assert seen == events
    (message,) = transcript.messages()
    assert message.content == "hi"


def test_reasoning_events_are_tolerated_and_not_persisted() -> None:
    # Reasoning is ephemeral: a cancelled run reconstructs only the durable text and tool messages.
    transcript = RunTranscript()
    transcript.add(ReasoningStartEvent(message_id="r1"))
    transcript.add(ReasoningMessageContentEvent(message_id="r1", delta="hmm…"))
    transcript.add(ReasoningEndEvent(message_id="r1"))
    transcript.add(TextMessageStartEvent(message_id="m1", role="assistant"))
    transcript.add(TextMessageContentEvent(message_id="m1", delta="answer"))

    (message,) = transcript.messages()
    assert (message.id, message.content) == ("m1", "answer")


# --- the outcome a result streamed with -------------------------------------------
#
# A failed run is persisted from this transcript rather than from a dump, so the
# outcome the stream stamped has to survive the rebuild or the call is stored as
# a success.


def _result(**kwargs: object) -> ToolCallResultEvent:
    return ToolCallResultEvent(message_id="t1", tool_call_id="c1", content="no", **kwargs)


def test_a_stamped_result_is_recorded_with_its_outcome() -> None:
    transcript = RunTranscript()
    transcript.add(stamp_outcome(_result(), "failed"))

    (tool,) = transcript.messages()
    assert tool.metadata == {OUTCOME_FIELD: "failed"}
    assert (tool.__pydantic_extra__ or {})[OUTCOME_FIELD] == "failed"


def test_an_unstamped_result_is_recorded_with_no_outcome() -> None:
    # Absent means success, and ``metadata`` stays absent rather than empty.
    transcript = RunTranscript()
    transcript.add(_result())

    (tool,) = transcript.messages()
    assert tool.metadata is None
    assert OUTCOME_FIELD not in (tool.__pydantic_extra__ or {})


def test_only_the_outcome_is_carried_over_from_the_event() -> None:
    # A completed run's dump has no event metadata, so a copy would store threads differently.
    transcript = RunTranscript()
    transcript.add(stamp_outcome(_result(metadata={"trace": "t-1"}), "denied"))

    (tool,) = transcript.messages()
    assert tool.metadata == {OUTCOME_FIELD: "denied"}


# --- lending a completed run's dump the ids the stream announced -------------------
#
# The shapes the session tests cannot reach through a ``FunctionModel``: each is
# a dump the stream does not line up with one-for-one, where the right answer is
# the dumped id rather than a neighbour's streamed one.


def _call(call_id: str) -> ToolCall:
    return ToolCall(id=call_id, type="function", function=FunctionCall(name="f", arguments="{}"))


def _calls_message(message_id: str, *call_ids: str) -> AssistantMessage:
    return AssistantMessage(
        id=message_id, role="assistant", tool_calls=[_call(c) for c in call_ids]
    )


def _streamed_call(transcript: RunTranscript, call_id: str, parent: str | None) -> None:
    transcript.add(
        ToolCallStartEvent(tool_call_id=call_id, tool_call_name="f", parent_message_id=parent)
    )
    transcript.add(ToolCallEndEvent(tool_call_id=call_id))


def _streamed_text(transcript: RunTranscript, message_id: str, text: str = "") -> None:
    transcript.add(TextMessageStartEvent(message_id=message_id, role="assistant"))
    if text:
        transcript.add(TextMessageContentEvent(message_id=message_id, delta=text))
    transcript.add(TextMessageEndEvent(message_id=message_id))


def _ids(messages: list[Any]) -> list[str]:
    return [message.id for message in messages]


def test_a_streamed_id_is_lent_to_one_message_only() -> None:
    # Two calls of one response stream under one parent; the dump flushes them as two messages.
    transcript = RunTranscript()
    _streamed_text(transcript, "p")
    _streamed_call(transcript, "c1", "p")
    _streamed_call(transcript, "c2", "p")

    restamped = transcript.with_streamed_ids(
        [_calls_message("d1", "c1"), _calls_message("d2", "c2")]
    )

    assert _ids(restamped) == ["p", "d2"]


def test_calls_streamed_under_different_parents_keep_the_dumped_id() -> None:
    transcript = RunTranscript()
    _streamed_call(transcript, "c1", "p1")
    _streamed_call(transcript, "c2", "p2")

    restamped = transcript.with_streamed_ids([_calls_message("d1", "c1", "c2")])

    assert _ids(restamped) == ["d1"]


def test_a_call_with_no_parent_keeps_the_dumped_id() -> None:
    # The protocol allows it, and the stream then announced no message id.
    transcript = RunTranscript()
    _streamed_call(transcript, "c1", None)

    restamped = transcript.with_streamed_ids([_calls_message("d1", "c1")])

    assert _ids(restamped) == ["d1"]


def test_text_answers_whose_counts_disagree_all_keep_the_dumped_ids() -> None:
    # Pairing the streamed id with the first answer would be a guess, and a wrong one names another.
    transcript = RunTranscript()
    _streamed_text(transcript, "s1", "same")

    restamped = transcript.with_streamed_ids(
        [
            AssistantMessage(id="d1", role="assistant", content="same"),
            AssistantMessage(id="d2", role="assistant", content="same"),
        ]
    )

    assert _ids(restamped) == ["d1", "d2"]


def test_an_announced_empty_text_still_counts_by_position() -> None:
    # messages() skips an empty draft but the dump keeps the empty text part, so count the drafts.
    transcript = RunTranscript()
    _streamed_text(transcript, "s1")
    _streamed_text(transcript, "s2", "answer")

    restamped = transcript.with_streamed_ids(
        [
            AssistantMessage(id="d1", role="assistant", content=""),
            AssistantMessage(id="d2", role="assistant", content="answer"),
        ]
    )

    assert _ids(restamped) == ["s1", "s2"]


def test_results_for_a_reused_call_id_pair_off_in_order() -> None:
    transcript = RunTranscript()
    transcript.add(ToolCallResultEvent(message_id="r1", tool_call_id="c1", content="first"))
    transcript.add(ToolCallResultEvent(message_id="r2", tool_call_id="c1", content="second"))

    restamped = transcript.with_streamed_ids(
        [
            ToolMessage(id="d1", role="tool", tool_call_id="c1", content="first"),
            ToolMessage(id="d2", role="tool", tool_call_id="c1", content="second"),
            ToolMessage(id="d3", role="tool", tool_call_id="c1", content="third"),
            ToolMessage(id="d4", role="tool", tool_call_id="never-streamed", content="x"),
        ]
    )

    assert _ids(restamped) == ["r1", "r2", "d3", "d4"]


def test_reasoning_pairs_by_position_and_other_messages_are_untouched() -> None:
    transcript = RunTranscript()
    transcript.add(ReasoningStartEvent(message_id="z1"))
    transcript.add(ReasoningMessageContentEvent(message_id="z1", delta="hmm"))
    user = UserMessage(id="u1", role="user", content="hi")

    restamped = transcript.with_streamed_ids(
        [user, ReasoningMessage(id="d1", role="reasoning", content="hmm")]
    )

    assert restamped[0] is user
    assert _ids(restamped) == ["u1", "z1"]


def test_a_restamped_tool_message_keeps_its_outcome() -> None:
    transcript = RunTranscript()
    transcript.add(ToolCallResultEvent(message_id="r1", tool_call_id="c1", content="no"))
    dumped = stamp_outcome(
        ToolMessage(id="d1", role="tool", tool_call_id="c1", content="no"), "denied"
    )

    (tool,) = transcript.with_streamed_ids([dumped])

    assert tool.id == "r1"
    assert tool.metadata == {OUTCOME_FIELD: "denied"}
    assert (tool.__pydantic_extra__ or {})[OUTCOME_FIELD] == "denied"


def test_reasoning_whose_text_disagrees_keeps_the_dumped_id() -> None:
    # One reasoning message each side, so the count alone would pair them.
    transcript = RunTranscript()
    transcript.add(ReasoningStartEvent(message_id="z1"))
    transcript.add(ReasoningMessageContentEvent(message_id="z1", delta="something else"))

    restamped = transcript.with_streamed_ids(
        [ReasoningMessage(id="d1", role="reasoning", content="hmm")]
    )

    assert _ids(restamped) == ["d1"]


def test_an_answer_whose_parts_the_dump_joined_still_pairs() -> None:
    # Consecutive text parts stream as one run and dump joined by a newline; do not split them.
    transcript = RunTranscript()
    _streamed_text(transcript, "s1", "first part")
    transcript.add(TextMessageContentEvent(message_id="s1", delta="second part"))

    restamped = transcript.with_streamed_ids(
        [AssistantMessage(id="d1", role="assistant", content="first part\nsecond part")]
    )

    assert _ids(restamped) == ["s1"]


def test_calls_whose_parent_streamed_other_text_keep_the_dumped_id() -> None:
    # Text, thinking, then a call: the dump holds the call alone, the text went with the call.
    transcript = RunTranscript()
    _streamed_text(transcript, "p", "A")
    _streamed_call(transcript, "c1", "p")

    restamped = transcript.with_streamed_ids([_calls_message("d1", "c1")])

    assert _ids(restamped) == ["d1"]


def test_a_signature_only_reasoning_still_pairs() -> None:
    # A thinking part with only a signature opens and closes reasoning with no text, still dumped.
    transcript = RunTranscript()
    transcript.add(ReasoningStartEvent(message_id="z1"))
    transcript.add(ReasoningEndEvent(message_id="z1"))

    restamped = transcript.with_streamed_ids(
        [ReasoningMessage(id="d1", role="reasoning", content="")]
    )

    assert _ids(restamped) == ["z1"]


def _snapshot(message_id: str, activity_type: str, **content: Any) -> ActivitySnapshotEvent:
    return ActivitySnapshotEvent(
        message_id=message_id, activity_type=activity_type, content=content
    )


def _activity(message_id: str, activity_type: str, **content: Any) -> ActivityMessage:
    return ActivityMessage(id=message_id, activity_type=activity_type, content=content)


def test_activities_pair_by_position_within_their_type() -> None:
    # The injected compaction streams and is never dumped; a file is dumped but never streamed.
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="first"))
    transcript.add(_snapshot("ours", "compaction", removed=4))
    transcript.add(_snapshot("s2", "pydantic_ai_compaction", content="second"))

    restamped = transcript.with_streamed_ids(
        [
            _activity("d1", "pydantic_ai_compaction", content="first"),
            _activity("file", "pydantic_ai_file", url="u"),
            _activity("d2", "pydantic_ai_compaction", content="second"),
        ]
    )

    assert _ids(restamped) == ["s1", "file", "s2"]


_STAMP: dict[str, Any] = {"connector": {"id": "7"}, "connectDomains": ["https://cdn.example"]}


def test_a_view_is_lent_the_id_and_the_connector_stamp_it_streamed_with() -> None:
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "mcp-apps", serverId="connector-7", **_STAMP))

    restamped = transcript.with_streamed_ids([_activity("d1", "mcp-apps", serverId="connector-7")])

    assert restamped == [_activity("s1", "mcp-apps", serverId="connector-7", **_STAMP)]


def test_a_stamped_view_of_another_server_lends_nothing() -> None:
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "mcp-apps", serverId="connector-7", **_STAMP))
    dumped = [_activity("d1", "mcp-apps", serverId="connector-8")]

    assert transcript.with_streamed_ids(dumped) == dumped


def test_only_a_view_has_a_connector_stamp_to_set_aside() -> None:
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="first", **_STAMP))
    dumped = [_activity("d1", "pydantic_ai_compaction", content="first")]

    assert transcript.with_streamed_ids(dumped) == dumped


def test_activities_whose_counts_disagree_keep_the_dumped_ids() -> None:
    # The first pair holds the same content, so only the count refuses it.
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="first"))

    restamped = transcript.with_streamed_ids(
        [
            _activity("d1", "pydantic_ai_compaction", content="first"),
            _activity("d2", "pydantic_ai_compaction", content="first"),
        ]
    )

    assert _ids(restamped) == ["d1", "d2"]


def test_an_activity_whose_content_disagrees_keeps_the_dumped_id() -> None:
    # One activity each side, so the count alone would pair them.
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="streamed"))

    restamped = transcript.with_streamed_ids(
        [_activity("d1", "pydantic_ai_compaction", content="dumped")]
    )

    assert _ids(restamped) == ["d1"]


def test_an_activity_a_delta_changed_keeps_the_dumped_id() -> None:
    # The patch is not applied, so the final content is unknown; no pairing with the snapshot.
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="first"))
    transcript.add(
        ActivityDeltaEvent(
            message_id="s1",
            activity_type="pydantic_ai_compaction",
            patch=[{"op": "replace", "path": "/content", "value": "first"}],
        )
    )

    restamped = transcript.with_streamed_ids(
        [_activity("d1", "pydantic_ai_compaction", content="first")]
    )

    assert _ids(restamped) == ["d1"]


def test_a_delta_with_no_snapshot_still_counts_its_activity() -> None:
    # The client was announced an activity it has no content for; the dumped one is not paired.
    transcript = RunTranscript()
    transcript.add(
        ActivityDeltaEvent(message_id="s0", activity_type="pydantic_ai_compaction", patch=[])
    )
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="first"))

    restamped = transcript.with_streamed_ids(
        [_activity("d1", "pydantic_ai_compaction", content="first")]
    )

    assert _ids(restamped) == ["d1"]


def test_a_second_snapshot_keeps_the_place_and_takes_the_content() -> None:
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="draft"))
    transcript.add(_snapshot("s2", "pydantic_ai_compaction", content="other"))
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="final"))

    restamped = transcript.with_streamed_ids(
        [
            _activity("d1", "pydantic_ai_compaction", content="final"),
            _activity("d2", "pydantic_ai_compaction", content="other"),
        ]
    )

    assert _ids(restamped) == ["s1", "s2"]


def test_a_snapshot_that_does_not_replace_keeps_the_first_content() -> None:
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="first"))
    transcript.add(
        ActivitySnapshotEvent(
            message_id="s1",
            activity_type="pydantic_ai_compaction",
            content={"content": "ignored"},
            replace=False,
        )
    )

    restamped = transcript.with_streamed_ids(
        [_activity("d1", "pydantic_ai_compaction", content="first")]
    )

    assert _ids(restamped) == ["s1"]


def test_a_dumped_canonical_system_is_not_a_difference() -> None:
    # An OpenAI compaction: the dump stamps canonical_system, which the stream has no response for.
    transcript = RunTranscript()
    transcript.add(
        _snapshot(
            "s1",
            "pydantic_ai_compaction",
            id="c1",
            provider_name="openai",
            provider_details={"encrypted_content": "x"},
        )
    )

    restamped = transcript.with_streamed_ids(
        [
            _activity(
                "d1",
                "pydantic_ai_compaction",
                id="c1",
                provider_name="openai",
                provider_details={"encrypted_content": "x"},
                canonical_system="openai",
            )
        ]
    )

    assert _ids(restamped) == ["s1"]


def test_a_difference_beside_the_canonical_system_still_refuses() -> None:
    transcript = RunTranscript()
    transcript.add(
        _snapshot(
            "s1",
            "pydantic_ai_compaction",
            id="c1",
            provider_name="openai",
            provider_details={"encrypted_content": "x"},
        )
    )

    restamped = transcript.with_streamed_ids(
        [
            _activity(
                "d1",
                "pydantic_ai_compaction",
                id="c1",
                provider_name="openai",
                provider_details={"encrypted_content": "y"},
                canonical_system="openai",
            )
        ]
    )

    assert _ids(restamped) == ["d1"]


def test_a_two_activity_type_with_a_delta_on_one_keeps_both_dumped_ids() -> None:
    # The delta empties only s2, but the type is judged whole: s1 is not lent either.
    transcript = RunTranscript()
    transcript.add(_snapshot("s1", "pydantic_ai_compaction", content="first"))
    transcript.add(_snapshot("s2", "pydantic_ai_compaction", content="second"))
    transcript.add(
        ActivityDeltaEvent(
            message_id="s2",
            activity_type="pydantic_ai_compaction",
            patch=[{"op": "replace", "path": "/content", "value": "second"}],
        )
    )

    restamped = transcript.with_streamed_ids(
        [
            _activity("d1", "pydantic_ai_compaction", content="first"),
            _activity("d2", "pydantic_ai_compaction", content="second"),
        ]
    )

    assert _ids(restamped) == ["d1", "d2"]


def test_a_failed_or_cancelled_run_stores_no_compaction_activity() -> None:
    transcript = RunTranscript()
    _streamed_text(transcript, "s1", "partial answer")
    transcript.add(_snapshot("a1", "pydantic_ai_compaction", content="summary"))

    stored = transcript.messages()

    assert [type(message) for message in stored] == [AssistantMessage]
    assert not any(isinstance(message, ActivityMessage) for message in stored)


def test_a_failed_or_cancelled_run_keeps_its_views_where_they_streamed() -> None:
    transcript = RunTranscript()
    _streamed_call(transcript, "c1", "a1")
    transcript.add(ToolCallResultEvent(message_id="t1", tool_call_id="c1", content="ok"))
    transcript.add(_snapshot("v1", "mcp-apps", resourceUri="ui://x"))
    transcript.add(_snapshot("v2", "mcp-apps", resourceUri="ui://y"))
    transcript.add(ActivityDeltaEvent(message_id="v2", activity_type="mcp-apps", patch=[]))

    stored = transcript.messages()

    assert [type(message) for message in stored] == [AssistantMessage, ToolMessage, ActivityMessage]
    assert stored[2].id == "v1"
    assert stored[2].content == {"resourceUri": "ui://x"}


def _streamed_thought(transcript: RunTranscript, message_id: str, text: str) -> None:
    transcript.add(ReasoningStartEvent(message_id=message_id))
    transcript.add(ReasoningMessageContentEvent(message_id=message_id, delta=text))


def _streamed_step(transcript: RunTranscript, n: int, thought: str) -> None:
    _streamed_thought(transcript, f"r{n}", thought)
    _streamed_call(transcript, f"c{n}", f"a{n}")
    transcript.add(ToolCallResultEvent(message_id=f"t{n}", tool_call_id=f"c{n}", content="ok"))


def _tool(message_id: str, call_id: str) -> ToolMessage:
    return ToolMessage(id=message_id, role="tool", tool_call_id=call_id, content="ok")


def test_a_compaction_that_cut_steps_leaves_their_reasoning_in_streamed_order() -> None:
    transcript = RunTranscript()
    _streamed_step(transcript, 1, "one")
    _streamed_thought(transcript, "empty", "")
    _streamed_step(transcript, 2, "two\nlines")
    dumped = [
        ReasoningMessage(id="d2", role="reasoning", content="twolines"),
        _calls_message("da2", "c2"),
        _tool("dt2", "c2"),
    ]

    restamped = transcript.with_streamed_steps(dumped)

    assert _ids(restamped) == ["r1", "a1", "t1", "r2", "a2", "t2"]
    assert restamped[0].content == "one"


def test_an_answer_that_reads_the_same_as_an_enqueued_note_is_kept() -> None:
    transcript = RunTranscript()
    note = {"id": "n1", "role": "user", "content": "a note"}
    transcript.add(_snapshot("delivery", ENQUEUED_MESSAGES_ACTIVITY_TYPE, messages=[note]))
    _streamed_text(transcript, "a1", "a note")
    cited = AssistantMessage(id="d1", role="assistant", content="a note", metadata={"cited": True})

    restamped = transcript.with_streamed_steps([cited], compacted=True)

    assert [(m.id, getattr(m, "metadata", None)) for m in restamped] == [
        ("delivery", None),
        ("a1", {"cited": True}),
    ]


def test_reasoning_a_dump_lacks_is_not_added_when_no_step_was_cut() -> None:
    transcript = RunTranscript()
    _streamed_step(transcript, 1, "one")
    dumped = [_calls_message("da1", "c1"), _tool("dt1", "c1")]

    assert _ids(transcript.with_streamed_steps(dumped)) == ["a1", "t1"]


def test_a_compacted_run_gets_back_only_the_activities_a_thread_stores() -> None:
    transcript = RunTranscript()
    transcript.add(_snapshot("chart", "chart", points=[1]))
    transcript.add(_snapshot("card", "mcp-apps", card=1))
    transcript.add(_snapshot("patched", "mcp-apps", card=2))
    transcript.add(ActivityDeltaEvent(message_id="patched", activity_type="mcp-apps", patch=[]))

    assert transcript.with_streamed_steps([]) == []
    assert [m.id for m in transcript.with_streamed_steps([], compacted=True)] == ["card"]
