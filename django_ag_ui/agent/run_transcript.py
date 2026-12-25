from __future__ import annotations

from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, TypeGuard, TypeVar

from ag_ui.core import (
    ActivityDeltaEvent,
    ActivityMessage,
    ActivitySnapshotEvent,
    AssistantMessage,
    BaseEvent,
    FunctionCall,
    Message,
    ReasoningMessage,
    ReasoningMessageContentEvent,
    ReasoningMessageEndEvent,
    ReasoningMessageStartEvent,
    ReasoningStartEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCall,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
    ToolMessage,
)
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.merge_streamed import merge_streamed
from django_ag_ui.agent.stamp_outcome import OUTCOME_FIELD, stamp_outcome
from django_ag_ui.agent.view_stamp import view_stamp
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE, MCP_APPS_ACTIVITY_TYPE
from django_ag_ui.persistence.utils import messages_from_jsonable

_TOOL_EVENTS = (ToolCallStartEvent, ToolCallArgsEvent, ToolCallEndEvent, ToolCallResultEvent)
_STARTS = (TextMessageStartEvent, ReasoningMessageStartEvent)
_CONTENTS = (TextMessageContentEvent, ReasoningMessageContentEvent)
_ENDS = (TextMessageEndEvent, ReasoningMessageEndEvent)

# The activities a run that does not complete still stores: what the model showed the user.
_SHOWN = (MCP_APPS_ACTIVITY_TYPE, FILE_ACTIVITY_TYPE)

_T = TypeVar("_T")
_S = TypeVar("_S")
_D = TypeVar("_D")


@dataclass
class _Draft:
    """An assistant message under construction."""

    message_id: str
    text: list[str] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class _Sent:
    """A message a host tool put on the stream, built as the client builds it."""

    opened: dict[str, Any]
    text: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def message(self) -> Message:
        built = {**self.opened, "content": "".join(self.text), "metadata": self.metadata}
        return messages_from_jsonable([built])[0]


@dataclass
class _PendingCall:
    """A tool call whose arguments are still streaming."""

    name: str
    parent_message_id: str | None
    args: list[str] = field(default_factory=list)


@dataclass
class _Activity:
    """A streamed activity: its type, and its content as the client last had it."""

    activity_type: str
    content: dict[str, Any] | None


class RunTranscript:
    """Accumulate a run's AG-UI events into the messages streamed so far."""

    def __init__(self) -> None:
        self._items: list[_Draft | _Sent | ToolMessage] = []
        self._sent: dict[str, _Sent] = {}
        self._pending_calls: dict[str, _PendingCall] = {}
        # Kept apart from the drafts, whose keys are not ids the stream announced.
        self._call_parents: list[tuple[str, str | None]] = []
        self._reasoning: dict[str, list[str]] = {}
        self._activities: dict[str, _Activity] = {}
        self._view_slots: dict[str, int] = {}
        self._order: list[tuple[str, str]] = []

    async def observe(self, stream: AsyncIterator[BaseEvent]) -> AsyncIterator[BaseEvent]:
        """Pass ``stream`` through unchanged, recording every event."""
        async for event in stream:
            self.add(event)
            yield event

    def add(self, event: BaseEvent) -> None:
        """Record one AG-UI event; content-free and sub-agent-tagged tool events are ignored."""
        if isinstance(event, _TOOL_EVENTS) and event.subagent_run_id is not None:
            return
        if self._add_sent(event):
            return
        if isinstance(event, TextMessageStartEvent):
            self._draft_for(event.message_id)
        elif isinstance(event, TextMessageContentEvent):
            self._draft_for(event.message_id).text.append(event.delta)
        elif isinstance(event, ToolCallStartEvent):
            self._pending_calls[event.tool_call_id] = _PendingCall(
                name=event.tool_call_name,
                parent_message_id=event.parent_message_id,
            )
            self._call_parents.append((event.tool_call_id, event.parent_message_id))
        elif isinstance(event, ToolCallArgsEvent):
            self._pending_calls[event.tool_call_id].args.append(event.delta)
        elif isinstance(event, ToolCallEndEvent):
            pending = self._pending_calls.pop(event.tool_call_id)
            call = ToolCall(
                id=event.tool_call_id,
                type="function",
                function=FunctionCall(name=pending.name, arguments="".join(pending.args)),
            )
            draft = self._draft_for(pending.parent_message_id or event.tool_call_id)
            if not draft.tool_calls:
                self._order.append(("calls", draft.message_id))
            draft.tool_calls.append(call)
        elif isinstance(event, ToolCallResultEvent):
            self._items.append(_tool_message(event))
            self._order.append(("result", event.message_id))
        elif isinstance(event, ReasoningStartEvent):
            self._reasoning_for(event.message_id)
        elif isinstance(event, ReasoningMessageContentEvent):
            self._reasoning_for(event.message_id).append(event.delta)
        elif isinstance(event, ActivitySnapshotEvent):
            self._snapshot(event)
        elif isinstance(event, ActivityDeltaEvent):
            self._activities.setdefault(
                event.message_id, _Activity(event.activity_type, None)
            ).content = None

    def _add_sent(self, event: BaseEvent) -> bool:
        """Record ``event`` if it is part of a message a host tool sent, and say whether it is."""
        if isinstance(event, _STARTS) and is_sent_by_tool(event):
            self._open_sent(event)
        elif isinstance(event, ReasoningStartEvent):
            return is_sent_by_tool(event)
        elif not isinstance(event, (*_CONTENTS, *_ENDS)) or event.message_id not in self._sent:
            return False
        sent = self._sent[event.message_id]
        if isinstance(event, _CONTENTS):
            sent.text.append(event.delta)
        sent.metadata.update(event.metadata or {})
        return True

    def _open_sent(self, event: TextMessageStartEvent | ReasoningMessageStartEvent) -> None:
        """Keep a place for a tool's message, unless it is a sub-agent's, which is live only."""
        if event.message_id in self._sent:
            return
        opened = {"id": event.message_id, "role": event.role or "assistant"}
        if isinstance(event, TextMessageStartEvent) and event.name is not None:
            opened["name"] = event.name
        sent = self._sent[event.message_id] = _Sent(opened)
        if event.subagent_run_id is None:
            self._items.append(sent)

    def messages(self) -> list[Message]:
        """The reconstructed messages, in stream order, with the views and files the run showed."""
        views: dict[int, list[Message]] = {}
        for message_id, slot in self._view_slots.items():
            if (content := self._activities[message_id].content) is not None:
                views.setdefault(slot, []).append(
                    ActivityMessage(
                        id=message_id,
                        role="activity",
                        activity_type=self._activities[message_id].activity_type,
                        content=content,
                    )
                )
        out: list[Message] = []
        for slot in range(len(self._items) + 1):
            out.extend(views.get(slot, []))
            if slot < len(self._items) and (message := _message(self._items[slot])) is not None:
                out.append(message)
        return out

    def with_streamed_ids(self, messages: Sequence[Message]) -> list[Message]:
        """``messages``, each under the id the stream announced for it."""
        messages = self._as_delivered(messages)
        results: dict[str, deque[str]] = {}
        for item in self._items:
            if isinstance(item, ToolMessage):
                results.setdefault(item.tool_call_id, deque()).append(item.id)
        parents: dict[str, deque[str | None]] = {}
        for call_id, parent in self._call_parents:
            parents.setdefault(call_id, deque()).append(parent)
        drafts = {
            item.message_id: "".join(item.text) for item in self._items if isinstance(item, _Draft)
        }
        texts = _by_position(
            [(item.message_id, "".join(item.text)) for item in self._items if _is_text_draft(item)],
            [message.content for message in messages if _is_text_answer(message)],
            _same_text,
        )
        reasonings = _by_position(
            [(message_id, "".join(deltas)) for message_id, deltas in self._reasoning.items()],
            [message.content for message in messages if isinstance(message, ReasoningMessage)],
            _same_text,
        )
        activities = self._activities_by_type(messages)

        claimed: set[str] = set()
        out: list[Message] = []
        for message in messages:
            if isinstance(message, ToolMessage):
                streamed = _take(results, message.tool_call_id)
            elif isinstance(message, AssistantMessage):
                streamed = (
                    _parent_holding(parents, message.tool_calls, drafts, message.content)
                    if message.tool_calls
                    else next(texts, None)
                )
            elif isinstance(message, ReasoningMessage):
                streamed = next(reasonings, None)
            elif isinstance(message, ActivityMessage):
                streamed = next(activities[message.activity_type], None)
            else:
                streamed = None
            if streamed is None or streamed in claimed:
                out.append(message)
                continue
            claimed.add(streamed)
            out.append(
                message.model_copy(update={"id": streamed, **self._stamp(message, streamed)})
            )
        return out

    def _stamp(self, message: Message, streamed: str) -> dict[str, Any]:
        """The content update lending ``message`` the connector stamp its activity streamed with."""
        if not isinstance(message, ActivityMessage):
            return {}
        stamp = view_stamp(message.activity_type, self._activities[streamed].content or {})
        return {"content": {**message.content, **stamp}} if stamp else {}

    def with_streamed_steps(
        self, messages: Sequence[Message], *, compacted: bool = False
    ) -> list[Message]:
        """``messages`` under streamed ids, with what the run streamed and its dump lacks."""
        return self._with_sent(self._with_cut_messages(messages, compacted=compacted))

    def _with_sent(self, messages: list[Message]) -> list[Message]:
        """``messages`` with each host tool's message after the streamed one it followed."""
        ids = {message.id for message in messages}
        callers = {
            call.id: message.id
            for message in messages
            if isinstance(message, AssistantMessage)
            for call in message.tool_calls or ()
        }
        followed: dict[str | None, list[Message]] = {}
        last: str | None = None
        for item in self._items:
            if isinstance(item, _Sent):
                followed.setdefault(last, []).append(item.message())
                continue
            held = item.id if isinstance(item, ToolMessage) else _held_id(item, callers)
            last = held if held in ids else last
        out = followed.pop(None, [])
        for message in messages:
            out += [message, *followed.pop(message.id, [])]
        return out

    def _with_cut_messages(self, messages: Sequence[Message], *, compacted: bool) -> list[Message]:
        """``messages`` under streamed ids, with the streamed ones a compaction cut from them."""
        streamed = self._streamed()
        keys = {(), *(_call_key(message) for message in messages)}
        if not compacted and all(_call_key(message) in keys for message in streamed):
            return self.with_streamed_ids(messages)
        return merge_streamed(self.with_streamed_ids(self._without_deliveries(messages)), streamed)

    def _without_deliveries(self, messages: Sequence[Message]) -> list[Message]:
        """``messages`` without each enqueued delivery the stream showed, whole or in part."""
        out = list(messages)
        texts = []
        for delivery in self._deliveries().values():
            wanted = [_without_id(message) for message in delivery]
            while (at := _run_at(out, wanted, 0)) is not None:
                del out[at : at + len(wanted)]
            texts += [said.get("content") for said in wanted if said.get("role") == "user"]
        return [m for m in out if m.role != "user" or _without_id(m).get("content") not in texts]

    def _deliveries(self) -> dict[str, list[Any]]:
        """The messages of each enqueued delivery whose content is known, by its activity's id."""
        return {
            message_id: activity.content["messages"]
            for message_id, activity in self._activities.items()
            if activity.activity_type == ENQUEUED_MESSAGES_ACTIVITY_TYPE
            and activity.content
            and activity.content.get("messages")
        }

    def _streamed(self) -> list[Message]:
        """What the run streamed and stores, in stream order, a tool's own messages aside."""
        parted = self._parted_by_a_delivery()
        drafts = {item.message_id: item for item in self._items if isinstance(item, _Draft)}
        out: list[Message | None] = []
        for kind, key in self._order:
            if kind == "text":
                draft = drafts[key]
                out.append(_message(replace(draft, tool_calls=[]) if key in parted else draft))
            elif kind == "calls" and key in parted:
                calls = drafts[key].tool_calls
                out.append(AssistantMessage(id="", role="assistant", tool_calls=calls))
            elif kind == "reasoning" and (content := "".join(self._reasoning[key])):
                out.append(ReasoningMessage(id=key, role="reasoning", content=content))
            elif kind == "activity":
                out.append(self._stored_activity(key))
            elif kind == "result":
                out += [m for m in self._items if isinstance(m, ToolMessage) and m.id == key]
        return [message for message in out if message is not None]

    def _parted_by_a_delivery(self) -> set[str]:
        """The messages whose text came before a delivery, and their calls, if any, after it."""
        deliveries = self._deliveries()
        parted: set[str] = set()
        before: set[str] = set()
        for kind, key in self._order:
            if kind == "activity" and key in deliveries:
                parted |= before
            elif kind == "text":
                before.add(key)
            elif kind == "calls":
                before.discard(key)
        return parted

    def _stored_activity(self, message_id: str) -> ActivityMessage | None:
        """The activity as last streamed, if a run stores its type and its content is known."""
        activity = self._activities[message_id]
        kinds = (*_SHOWN, ENQUEUED_MESSAGES_ACTIVITY_TYPE)
        if activity.activity_type not in kinds or not activity.content:
            return None
        return ActivityMessage(
            id=message_id,
            role="activity",
            activity_type=activity.activity_type,
            content=activity.content,
        )

    def _reasoning_for(self, message_id: str) -> list[str]:
        if message_id not in self._reasoning:
            self._order.append(("reasoning", message_id))
            self._reasoning[message_id] = []
        return self._reasoning[message_id]

    def _snapshot(self, event: ActivitySnapshotEvent) -> None:
        """Record an ``ACTIVITY_SNAPSHOT``, the way the client applies one."""
        known = self._activities.get(event.message_id)
        if known is None and event.activity_type in _SHOWN:
            self._view_slots[event.message_id] = len(self._items)
        if known is None:
            self._order.append(("activity", event.message_id))
            self._activities[event.message_id] = _Activity(event.activity_type, event.content)
        elif event.replace is not False:
            known.content = event.content

    def _as_delivered(self, messages: Sequence[Message]) -> list[Message]:
        """``messages`` with each enqueued delivery the stream showed back in its activity."""
        out = list(messages)
        start = 0
        for message_id, activity in self._activities.items():
            if activity.activity_type != ENQUEUED_MESSAGES_ACTIVITY_TYPE:
                continue
            content = activity.content or {}
            wanted = [_without_id(message) for message in content.get("messages") or []]
            at = _run_at(out, wanted, start)
            if at is None:
                return list(messages)
            out[at : at + len(wanted)] = [
                ActivityMessage(
                    id=message_id,
                    role="activity",
                    activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE,
                    content=content,
                )
            ]
            start = at + 1
        return out

    def _activities_by_type(self, messages: Sequence[Message]) -> dict[str, Iterator[str]]:
        """The streamed activity ids to lend, per type ``messages`` dumps an activity of."""
        dumped: dict[str, list[dict[str, Any]]] = {}
        for message in messages:
            if isinstance(message, ActivityMessage):
                dumped.setdefault(message.activity_type, []).append(message.content)
        return {
            activity_type: _by_content(
                [
                    (message_id, _unstamped(activity_type, activity.content))
                    for message_id, activity in self._activities.items()
                    if activity.activity_type == activity_type
                ],
                [_unstamped(activity_type, content) for content in contents],
            )
            for activity_type, contents in dumped.items()
        }

    def _draft_for(self, message_id: str) -> _Draft:
        for item in reversed(self._items):
            if isinstance(item, _Draft) and item.message_id == message_id:
                return item
        draft = _Draft(message_id=message_id)
        self._items.append(draft)
        self._order.append(("text", message_id))
        return draft


def _held_id(draft: _Draft, callers: dict[str, str]) -> str | None:
    """The id of the dumped message ``draft`` became, found by its call when it made one."""
    return callers.get(draft.tool_calls[0].id) if draft.tool_calls else draft.message_id


def _message(item: _Draft | _Sent | ToolMessage) -> Message | None:
    """The message ``item`` has streamed so far, or ``None`` while it holds nothing."""
    if isinstance(item, ToolMessage):
        return item
    if isinstance(item, _Sent):
        return item.message()
    content = "".join(item.text) or None
    tool_calls = list(item.tool_calls) or None
    if content is None and tool_calls is None:
        return None
    return AssistantMessage(
        id=item.message_id, role="assistant", content=content, tool_calls=tool_calls
    )


def _call_key(message: Message) -> tuple[str, ...]:
    """What a streamed call or result shares with its dumped copy; nothing for another message."""
    if isinstance(message, ToolMessage):
        return "tool", message.tool_call_id
    if isinstance(message, AssistantMessage) and message.tool_calls:
        return "calls", *(call.id for call in message.tool_calls)
    return ()


def _is_text_draft(item: _Draft | _Sent | ToolMessage) -> TypeGuard[_Draft]:
    """Whether ``item`` is a model's streamed message that carried no tool call."""
    if not isinstance(item, _Draft):
        return False
    return not item.tool_calls


def _is_text_answer(message: Message) -> TypeGuard[AssistantMessage]:
    """Whether ``message`` is a dumped assistant message that carries no tool call."""
    if not isinstance(message, AssistantMessage):
        return False
    return not message.tool_calls


def _by_position(
    streamed: list[tuple[str, _S]], dumped: list[_D], same: Callable[[_S, _D], bool]
) -> Iterator[str]:
    """The ids of ``streamed`` in order, when it pairs one-for-one with ``dumped``."""
    if len(streamed) != len(dumped):
        return iter(())
    if not all(same(text, content) for (_, text), content in zip(streamed, dumped, strict=False)):
        return iter(())
    return iter([message_id for message_id, _ in streamed])


def _by_content(
    streamed: list[tuple[str, dict[str, Any] | None]], dumped: list[dict[str, Any] | None]
) -> Iterator[str]:
    """For each of ``dumped``, the id of the first unclaimed ``streamed`` it equals: all or none."""
    pool = list(streamed)
    out: list[str] = []
    for content in dumped:
        at = next((i for i, (_, seen) in enumerate(pool) if _same_content(seen, content)), None)
        if at is None:
            return iter(())
        out.append(pool.pop(at)[0])
    return iter(() if pool else out)


def _without_id(message: Any) -> Any:
    """A dumped message as JSON without its id, which each dump mints afresh."""
    if isinstance(message, dict):
        return {key: value for key, value in message.items() if key != "id"}
    return message.model_dump(mode="json", by_alias=True, exclude_none=True, exclude={"id"})


def _run_at(messages: Sequence[Message], wanted: list[Any], start: int) -> int | None:
    """Where ``wanted`` sits whole in ``messages`` at or past ``start``, or ``None``."""
    if not wanted:
        return None
    for at in range(start, len(messages) - len(wanted) + 1):
        window = messages[at : at + len(wanted)]
        if [_without_id(message) for message in window] == wanted:
            return at
    return None


def _same_text(streamed: str, dumped: str | None) -> bool:
    """Whether a streamed text and a dumped content are one text."""
    return streamed.replace("\n", "") == (dumped or "").replace("\n", "")


def _same_content(streamed: dict[str, Any] | None, dumped: dict[str, Any] | None) -> bool:
    """Whether a streamed activity's content, which a delta leaves unknown, is the dumped one."""
    return streamed is not None and streamed == dumped


def _unstamped(activity_type: str, content: dict[str, Any] | None) -> dict[str, Any] | None:
    """``content`` without what only one side adds: ``canonical_system``, a connector stamp."""
    if content is None:
        return None
    dropped = {"canonical_system", *view_stamp(activity_type, content)}
    return {key: value for key, value in content.items() if key not in dropped}


def _take(queues: dict[str, deque[_T]], key: str) -> _T | None:
    """The next value queued under ``key``, or ``None`` once there is none."""
    queue = queues.get(key)
    if not queue:
        return None
    return queue.popleft()


def _parent_holding(
    parents: dict[str, deque[str | None]],
    calls: list[ToolCall],
    drafts: dict[str, str],
    content: str | None,
) -> str | None:
    """The parent ``calls`` share, when the message it streamed held ``content``."""
    parent = _shared_parent(parents, calls)
    if parent is None:
        return None
    if not _same_text(drafts.get(parent, ""), content):
        return None
    return parent


def _shared_parent(parents: dict[str, deque[str | None]], calls: list[ToolCall]) -> str | None:
    """The one message id every call in ``calls`` streamed under, or ``None``."""
    found = {_take(parents, call.id) for call in calls}
    if len(found) != 1:
        return None
    return found.pop()


def _tool_message(event: ToolCallResultEvent) -> ToolMessage:
    """The stored tool message for a result event, carrying its outcome if it had one."""
    message = ToolMessage(
        id=event.message_id,
        role="tool",
        content=event.content,
        tool_call_id=event.tool_call_id,
    )
    outcome = (event.metadata or {}).get(OUTCOME_FIELD)
    if outcome is None:
        return message
    return stamp_outcome(message, outcome)


__all__ = ["RunTranscript"]
