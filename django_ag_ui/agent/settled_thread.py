from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from itertools import pairwise
from typing import Any

from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    Message,
    ReasoningMessage,
    ToolMessage,
    UserMessage,
)

from django_ag_ui.agent.calls_of import calls_of
from django_ag_ui.agent.message_key import message_key
from django_ag_ui.agent.reads_alike import reads_alike
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.agent.unanswered_calls import unanswered_calls
from django_ag_ui.agent.with_settled_notes import with_settled_notes
from django_ag_ui.agent.without_calls import without_calls
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.utils import messages_from_jsonable


def settled_thread(
    logged: LoggedThread,
    row: Sequence[Message],
    *,
    told: Sequence[Message],
    made: Sequence[Message],
    waiting: Collection[str],
    asked: Collection[str],
    posted: Sequence[Message],
    compacted: bool,
) -> tuple[list[Message], list[Message]]:
    """The thread the ``logged`` run left, and the steps at its end that its snapshot lacks."""
    streamed = logged.transcript.streamed()
    calls = {call.id for message in [*streamed, *made] for call in calls_of(message)}
    made = [m for m in made if not isinstance(m, ToolMessage) or m.tool_call_id in calls]
    steps = strip_binary_content(logged.transcript.with_streamed_steps(made, compacted=True))
    steps = _unbroken(steps, streamed, made)
    steps = without_calls(steps, unanswered_calls(steps).difference(waiting))
    sent = _sent_whole(logged, [*row, *posted, *told, *logged.queued.values()])
    left = logged.left.difference(message.id for message in row)
    before = with_settled_notes(_before(logged, sent, asked), logged.noted)
    thread = [*_less_unread(before, left, told), *steps]
    thread = [message for message in thread if message.id not in logged.removed]
    thread = _as_stored(thread, row, logged, asked, compacted=compacted)
    held = {message_key(message) for message in made}
    known = max((at for at, step in enumerate(steps, 1) if message_key(step) in held), default=0)
    return _with_models(thread, told), steps[known:]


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


def _sent_whole(logged: LoggedThread, copies: Iterable[Message]) -> dict[str, UserMessage]:
    """The prompts of ``copies`` that the log names by their digest, having left their files out."""
    named = [(m, _digest(m)) for m in copies if isinstance(m, UserMessage)]
    return {m.id: m for m, digest in named if digest and digest == logged.cut.get(m.id)}


def _digest(message: UserMessage) -> str | None:
    """What the copy names ``message`` by, if it has files that the copy leaves out."""
    return ThreadBeforeRun.entry([message])["value"]["cut"].get(message.id)


def _before(
    logged: LoggedThread, sent: Mapping[str, UserMessage], asked: Collection[str]
) -> list[Message]:
    whole = [m for m in logged.before if "role" in m]
    named = {message.id: message for message in messages_from_jsonable(whole)}
    before: list[Message] = []
    for held in logged.before:
        message = named.get(held["id"])
        if message is not None and message.subagent_run_id is not None:
            continue
        if held["id"] in sent:
            message = sent[held["id"]]
        elif message is None and held["id"] in asked:
            # Its files are in no store any more, and its place still tells the turns apart.
            message = UserMessage(id=held["id"], content="")
        if message is not None:
            before.append(message)
    return split_saved_run(before)[0]


def _less_unread(
    before: Sequence[Message], left: Collection[str], told: Sequence[Message]
) -> list[Message]:
    """``before`` less the steps ``left`` of a prompt sent again, once the snapshot lost them."""
    read = {message_key(message) for message in told}
    kept: list[Message] = []
    is_read = True
    for message in before:
        if message.id not in left:
            is_read = True
        elif not isinstance(message, ActivityMessage):
            is_read = message_key(message) in read
        if is_read:
            kept.append(message)
    return kept


def _as_stored(
    thread: Sequence[Message],
    row: Sequence[Message],
    logged: LoggedThread,
    asked: Collection[str],
    *,
    compacted: bool,
) -> list[Message]:
    """``thread`` as ``row`` has it up to the last message of both, in the order of ``thread``."""
    stored = {message.id: message for message in row}
    own = logged.turn | logged.edited

    def as_held(message: Message) -> Message:
        held = stored.get(message.id)
        if held is None or (message.id in own and not reads_alike(message, held)):
            return message
        return _less_empty_text(held, message)

    def is_shared(message: Message) -> bool:
        if message.id not in stored or message.id in logged.turn:
            return False
        return logged.follows_row or _is_less_files(stored[message.id], message)

    sent = next((at for at, message in enumerate(row) if message.id in own), len(row))
    began_on = {message["id"] for message in logged.before}
    is_as_begun = bool(row) and logged.follows_row and began_on.issuperset(m.id for m in row[:sent])
    is_as_begun = is_as_begun and not _has_other_answer(row, logged)
    began_on = began_on - logged.turn if is_as_begun else set()
    shared = (at for at, m in enumerate(thread, 1) if is_shared(m) or m.id in began_on)
    end = max(shared, default=0)
    ahead = thread[:end]
    held = [False, *(message.id in stored for message in ahead), False]
    kept = [
        as_held(message)
        for at, message in enumerate(ahead, 1)
        if held[at] or (_is_unposted(message) and held[at - 1 if _is_delivery(message) else at + 1])
    ]
    since = [as_held(m) if m.id in logged.turn else m for m in thread[end:]]
    known = {*asked, *(message.id for message in thread)}
    sent_at = sent if compacted and logged.continues_row else 0
    return [*_with_added(kept, row, known, logged.turn, sent_at), *since]


def _has_other_answer(row: Sequence[Message], logged: LoggedThread) -> bool:
    """Whether a host changed the answer of a prompt that was posted again and kept its own."""
    ids = [message["id"] for message in logged.before]
    answered = {
        one for one, after in pairwise(ids) if one in logged.turn and after not in logged.turn
    }
    prompt: str | None = None
    for message in row:
        if isinstance(message, UserMessage):
            prompt = message.id
        elif prompt in answered and message.id not in ids:
            return True
    return False


def _is_delivery(message: Message) -> bool:
    is_activity = isinstance(message, ActivityMessage)
    return is_activity and message.activity_type == ENQUEUED_MESSAGES_ACTIVITY_TYPE


def _is_unposted(message: Message) -> bool:
    """Whether a row can lack ``message`` though no host took it out: the model still reads it."""
    return isinstance(message, ReasoningMessage) or _is_delivery(message)


def _less_empty_text(stored: Message, message: Message) -> Message:
    """``stored``, less the empty text a client posts for calls that said nothing."""
    if not isinstance(message, AssistantMessage) or message.content is not None:
        return stored
    return stored.model_copy(update={"content": None}) if stored.content == "" else stored


def _with_added(
    kept: Sequence[Message],
    row: Sequence[Message],
    known: Collection[str],
    again: Collection[str],
    sent_at: int,
) -> list[Message]:
    """``kept`` with what a host added to ``row``: not the ``known``, nor a turn sent ``again``."""
    ids = {message.id for message in kept}
    end = max((at for at, message in enumerate(row, 1) if message.id in ids), default=0)
    end = max(end, sent_at)
    added: dict[str | None, list[Message]] = {}
    after: str | None = None
    is_old_turn = False
    for message in row[:end]:
        if message.id in ids:
            after = message.id
            is_old_turn = False
        elif message.id in again:
            is_old_turn = True
        elif message.id not in known and not is_old_turn:
            added.setdefault(after, []).append(message)
    out = added.get(None, [])
    for message in kept:
        out += [message, *added.get(message.id, [])]
    return out


def _is_less_files(stored: Message, message: Message) -> bool:
    """Whether ``stored`` is ``message``, or that less files a host took out."""
    if not isinstance(message, UserMessage) or not isinstance(stored, UserMessage):
        return True
    posted, held = ThreadPrompt.of(message), ThreadPrompt.of(stored)
    return posted.text == held.text and {*held.files} <= {*posted.files}


__all__ = ["settled_thread"]
