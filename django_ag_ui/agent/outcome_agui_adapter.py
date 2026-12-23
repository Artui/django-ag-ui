from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field, fields
from typing import Any, cast

from ag_ui.core import (
    ActivityMessage,
    ActivitySnapshotEvent,
    BaseEvent,
    Message,
    RunAgentInput,
    RunErrorEvent,
    ToolCallResultEvent,
    ToolMessage,
)
from pydantic_ai.messages import (
    EnqueuedMessagesEvent,
    FilePart,
    FunctionToolResultEvent,
    ModelMessage,
    ModelResponse,
    NativeToolReturnPart,
    OutputToolResultEvent,
    # Deprecated from pydantic-ai 2.60, where a retry became the call's own
    # ``ToolReturnPart``, and still what every release below it emits for one,
    # the declared floor among them. Named until the floor passes 2.60, so
    # every use carries the same suppression.
    RetryPromptPart,  # ty: ignore[deprecated]
    TextPart,
    ToolReturnPart,
)
from pydantic_ai.ui import UIEventStream
from pydantic_ai.ui._adapter import enqueued_messages_for_client
from pydantic_ai.ui.ag_ui import AGUIAdapter, AGUIEventStream

from django_ag_ui.agent.message_citations.message_citations import message_citations
from django_ag_ui.agent.message_citations.stamp_citations import stamp_citations
from django_ag_ui.agent.message_citations.with_dumped_citations import with_dumped_citations
from django_ag_ui.agent.serving_model_id import ServingModelId
from django_ag_ui.agent.split_joined_texts import split_joined_texts
from django_ag_ui.agent.stamp_answered_by import ANSWERED_BY_FIELD, stamp_answered_by
from django_ag_ui.agent.stamp_model_id import stamp_model_id
from django_ag_ui.agent.stamp_outcome import stamp_outcome
from django_ag_ui.agent.utils import run_error_code, run_error_message
from django_ag_ui.agent.with_dumped_model_id import with_dumped_model_id
from django_ag_ui.agent.with_prompt_metadata import with_prompt_metadata

# The run input carries these; passing them beside it makes upstream warn.
_RUN_IDENTITY = frozenset({"thread_id", "run_id"})
# The stream's settings a dump takes too.
_DUMP_SETTINGS = ("ag_ui_version", "preserve_file_data", "default_ui_visibility")


@dataclass
class OutcomeAGUIAdapter(AGUIAdapter[Any, Any]):
    """An ``AGUIAdapter`` whose ``TOOL_CALL_RESULT`` events say how the call went."""

    serving_model: ServingModelId = field(default_factory=ServingModelId)

    def build_event_stream(self) -> UIEventStream[RunAgentInput, BaseEvent, Any, Any]:
        """Build the outcome-forwarding event stream."""
        upstream = super().build_event_stream()
        return _OutcomeEventStream(
            **{
                field.name: getattr(upstream, field.name)
                for field in fields(upstream)
                if field.init and field.name not in _RUN_IDENTITY
            },
            serving_model=self.serving_model,
        )

    @classmethod
    def dump_messages(cls, messages: Sequence[ModelMessage], **kwargs: Any) -> list[Message]:
        """``AGUIAdapter.dump_messages``, each tool result stamped as the stream stamps it."""
        outcomes = _outcomes_by_call(messages)
        marks = _answered_by_call(messages)
        dumped = with_prompt_metadata(messages, super().dump_messages(messages, **kwargs))
        return [_with_stored_marks(message, outcomes, marks) for message in dumped]

    @staticmethod
    def _dump_response_parts(msg: ModelResponse, **kwargs: Any) -> list[Message]:
        """Upstream's dump of one response, split as streamed, stamped with citations and model."""
        dumped = split_joined_texts(msg, AGUIAdapter._dump_response_parts(msg, **kwargs))
        dumped = with_dumped_citations(msg, dumped)
        return with_dumped_model_id(msg, dumped)


@dataclass
class _OutcomeEventStream(AGUIEventStream[Any, Any]):
    """``AGUIEventStream`` stamping tool results with outcomes, text ends with citations, model."""

    serving_model: ServingModelId = field(default_factory=ServingModelId)
    _text: str = field(default="", init=False)
    _citations: list[dict[str, Any]] = field(default_factory=list, init=False)

    def handle_text_start(
        self, part: TextPart, follows_text: bool = False
    ) -> AsyncIterator[BaseEvent]:
        if not follows_text:
            self._text, self._citations = "", []
        return super().handle_text_start(part, follows_text)

    async def handle_text_end(
        self, part: TextPart, followed_by_text: bool = False
    ) -> AsyncIterator[BaseEvent]:
        at, self._text = len(self._text), self._text + part.content
        self._citations += message_citations(self._text, at, part.citations or [])
        serving = self.serving_model
        async for event in super().handle_text_end(part, followed_by_text):
            cited = stamp_citations(event, self._citations)
            yield stamp_model_id(cited, serving.model_id, fallback=serving.fallback)

    async def handle_file(self, part: FilePart) -> AsyncIterator[BaseEvent]:
        # Upstream streams nothing for a file, so this sends what its dump stores.
        if not self.preserve_file_data:
            return
        self.new_message_id()
        response = ModelResponse(parts=[part])
        for dumped in AGUIAdapter._dump_response_parts(response, preserve_file_data=True):
            file = cast("ActivityMessage", dumped)
            yield ActivitySnapshotEvent(
                message_id=file.id, activity_type=file.activity_type, content=file.content
            )

    async def handle_enqueued_messages(
        self, event: EnqueuedMessagesEvent
    ) -> AsyncIterator[BaseEvent]:
        # Upstream dumps with its own class, so the content is redone as the thread stores it.
        async for streamed in super().handle_enqueued_messages(event):
            activity = cast("ActivitySnapshotEvent", streamed)
            shown = enqueued_messages_for_client(
                event.messages, manage_system_prompt=self.manage_system_prompt
            )
            dumped = OutcomeAGUIAdapter.dump_messages(shown, **_dump_settings(self))
            entries = [m.model_dump(mode="json", by_alias=True, exclude_none=True) for m in dumped]
            yield activity.model_copy(update={"content": {"messages": entries}})

    def handle_function_tool_result(
        self, event: FunctionToolResultEvent
    ) -> AsyncIterator[BaseEvent]:
        return _with_outcome(
            super().handle_function_tool_result(event),
            _forwardable_outcome(event.part),
            _answered_by(event.part),
        )

    def handle_output_tool_result(self, event: OutputToolResultEvent) -> AsyncIterator[BaseEvent]:
        return _with_outcome(
            super().handle_output_tool_result(event),
            _forwardable_outcome(event.part),
            _answered_by(event.part),
        )

    def handle_builtin_tool_return(self, part: NativeToolReturnPart) -> AsyncIterator[BaseEvent]:
        return _with_outcome(
            super().handle_builtin_tool_return(part), _forwardable_outcome(part), None
        )

    async def on_error(self, error: Exception) -> AsyncIterator[BaseEvent]:
        code = run_error_code(error)
        async for event in super().on_error(error):
            yield (
                event.model_copy(
                    update={"code": code, "message": run_error_message(error, event.message)}
                )
                if isinstance(event, RunErrorEvent)
                else event
            )


def _dump_settings(stream: object) -> dict[str, Any]:
    """What ``stream`` dumps by; pydantic-ai 2.69 has no ``default_ui_visibility`` to hand on."""
    return {name: getattr(stream, name) for name in _DUMP_SETTINGS if hasattr(stream, name)}


def _forwardable_outcome(
    part: ToolReturnPart | NativeToolReturnPart | RetryPromptPart,  # ty: ignore[deprecated]
) -> str | None:
    """The part's outcome when it is worth putting on the wire, else ``None``."""
    if isinstance(part, RetryPromptPart):  # ty: ignore[deprecated]
        return None
    if part.outcome == "retried":
        return None
    if part.outcome == "success":
        return None
    return part.outcome


def _outcomes_by_call(messages: Sequence[ModelMessage]) -> dict[str, str]:
    """Each function or output tool call's forwardable outcome, keyed by call id."""
    outcomes: dict[str, str] = {}
    for message in messages:
        for part in message.parts:
            if not isinstance(part, ToolReturnPart):
                continue
            outcome = _forwardable_outcome(part)
            if outcome is not None:
                outcomes[part.tool_call_id] = outcome
    return outcomes


def _answered_by(part: object) -> str | None:
    """The mark a tool result's metadata carries for who answered its approval, if any."""
    metadata = getattr(part, "metadata", None)
    mark = metadata.get(ANSWERED_BY_FIELD) if isinstance(metadata, dict) else None
    return mark if isinstance(mark, str) else None


def _answered_by_call(messages: Sequence[ModelMessage]) -> dict[str, str]:
    """Each tool call's answered-by mark, keyed by call id."""
    marks: dict[str, str] = {}
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolReturnPart) and (mark := _answered_by(part)) is not None:
                marks[part.tool_call_id] = mark
    return marks


def _with_stored_marks(
    message: Message, outcomes: Mapping[str, str], marks: Mapping[str, str]
) -> Message:
    """``message``, stamped when it is the result of a call ``outcomes`` or ``marks`` names."""
    if not isinstance(message, ToolMessage):
        return message
    outcome = outcomes.get(message.tool_call_id)
    if outcome is not None:
        message = stamp_outcome(message, outcome)
    mark = marks.get(message.tool_call_id)
    return message if mark is None else stamp_answered_by(message, mark)


async def _with_outcome(
    events: AsyncIterator[BaseEvent], outcome: str | None, answered_by: str | None
) -> AsyncIterator[BaseEvent]:
    """Forward ``events``, stamping ``outcome`` and ``answered_by`` onto every tool result."""
    async for event in events:
        if isinstance(event, ToolCallResultEvent):
            if outcome is not None:
                event = stamp_outcome(event, outcome)
            if answered_by is not None:
                event = stamp_answered_by(event, answered_by)
        yield event


__all__ = ["OutcomeAGUIAdapter"]
