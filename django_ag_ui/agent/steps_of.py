from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from ag_ui.core import AssistantMessage, Message, ToolMessage

from django_ag_ui.agent.calls_of import calls_of
from django_ag_ui.agent.message_key import message_key
from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.unanswered_calls import unanswered_calls
from django_ag_ui.agent.with_deliveries import with_deliveries
from django_ag_ui.agent.without_calls import without_calls


def steps_of(
    transcript: RunTranscript | None,
    made: Sequence[Message],
    *,
    waiting: Collection[str],
    told: Sequence[Message],
) -> list[Message]:
    """What the run said and did: its log, with what only the snapshot has."""
    streamed = [] if transcript is None else transcript.streamed()
    if transcript is None or not streamed:
        steps = strip_binary_content(with_deliveries(made))
    else:
        calls = {call.id for message in [*streamed, *made] for call in calls_of(message)}
        made = [m for m in made if not isinstance(m, ToolMessage) or m.tool_call_id in calls]
        steps = strip_binary_content(transcript.with_streamed_steps(made, compacted=True))
        steps = _unbroken(steps, streamed, made)
    steps = without_calls(steps, unanswered_calls(steps).difference(waiting))
    return _with_models(steps, told)


def _unbroken(
    steps: Sequence[Message], streamed: Sequence[Message], made: Sequence[Message]
) -> list[Message]:
    """``steps`` with the answer whose end never reached the log as the snapshot has it."""
    begun, whole = streamed[-1] if streamed else None, made[-1] if made else None
    if not isinstance(begun, AssistantMessage) or not isinstance(whole, AssistantMessage):
        return [*steps]
    cut = begun.content or ""
    if begun.tool_calls or not cut or cut == whole.content:
        return [*steps]
    if not (whole.content or "").startswith(cut):
        return [*steps]
    kept = [step for step in steps if step.id != begun.id]
    return [
        step.model_copy(update={"id": begun.id}) if step.id == whole.id else step for step in kept
    ]


def _with_models(thread: Sequence[Message], told: Sequence[Message]) -> list[Message]:
    """``thread``, each answer that does not name its model with what the snapshot says of it."""
    known: dict[object, list[Any]] = {}
    for message in told:
        if isinstance(message, AssistantMessage):
            known.setdefault(message_key(message), []).append(message.metadata)
    out: list[Message] = []
    for message in reversed(thread):
        if isinstance(message, AssistantMessage) and (found := known.get(message_key(message))):
            metadata = found.pop()
            if message.metadata is None and metadata:
                message = message.model_copy(update={"metadata": metadata})
        out.append(message)
    return out[::-1]


__all__ = ["steps_of"]
