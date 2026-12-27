from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import replace
from types import MappingProxyType

from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    Message,
    ToolMessage,
    UserMessage,
)
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)

from django_ag_ui.agent.is_copied_prompt import is_copied_prompt
from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.agent.types.said_prompt import SaidPrompt
from django_ag_ui.agent.with_paired_results import with_paired_results
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE


def full_transcript(
    kept: Sequence[Message],
    row: Sequence[Message],
    *,
    resubmitted: Collection[str] = (),
    unsaved: Sequence[Message] | None = None,
    named: Collection[str] = (),
    answered: Collection[str] = (),
    prompts: Mapping[str, SaidPrompt] = MappingProxyType({}),
    lost: Iterable[UserMessage] = (),
) -> list[Message]:
    """The row to a resubmitted prompt, an ``answered`` call or its last ``kept``, or all of it."""
    positions = {message.id: index for index, message in enumerate(row)}
    cut = next(
        (i for i, m in enumerate(row) if isinstance(m, UserMessage) and m.id in resubmitted), None
    )
    if cut is not None:
        return [message for message in row[:cut] if not _answers(message, answered)]
    past = _past_calls(row, answered)
    if unsaved is not None:
        added = _added([*kept, *unsaved], row, positions, named, prompts, lost)
        whole = [*(row[:past] if past and not added else row), *added]
        return with_paired_results(whole, (), stored=positions)
    shared = [index for index, message in enumerate(kept) if message.id in positions]
    last = max(shared, key=lambda index: positions[kept[index].id], default=-1)
    end = _end_of_step(row, positions[kept[last].id] + 1) if shared else 0
    told = [[one.text] for message in row[end:past] for one in said_prompts(message)]
    tail = [
        message
        for message in kept[last + 1 :]
        if message.id not in positions
        and (message.id in named or [one.text for one in said_prompts(message)] not in told)
    ]
    return with_paired_results([*row[: max(end, past)], *tail], kept, stored=positions)


def _past_calls(row: Sequence[Message], answered: Collection[str]) -> int:
    """Where the run whose calls are ``answered`` ends in ``row``, or 0 when it holds none."""
    asked = [
        index
        for index, message in enumerate(row)
        if isinstance(message, AssistantMessage)
        and any(call.id in answered for call in message.tool_calls or ())
    ]
    if not asked:
        return 0
    end = asked[-1] + 1
    while end < len(row) and not _begins_a_turn(row[end], answered):
        end += 1
    return end


def _begins_a_turn(message: Message, answered: Collection[str]) -> bool:
    """Whether ``message`` is what a client posted after the ``answered`` calls were made."""
    if isinstance(message, UserMessage):
        return not _goes_along(message)
    return _answers(message, answered)


def _answers(message: Message, calls: Collection[str]) -> bool:
    return isinstance(message, ToolMessage) and message.tool_call_id in calls


def _added(
    history: Sequence[Message],
    row: Sequence[Message],
    positions: Mapping[str, int],
    named: Collection[str],
    prompts: Mapping[str, SaidPrompt],
    lost: Iterable[UserMessage],
) -> list[Message]:
    """What ``row`` lacks of ``history``, which may hold an unnamed copy of a ``lost`` prompt."""
    shared = [index for index, message in enumerate(history) if message.id in positions]
    last = max(shared, default=-1)
    end = max((positions[history[index].id] for index in shared), default=-1)
    later = [one for message in row[end + 1 :] for one in said_prompts(message)]
    posted = [one for message in lost for one in said_prompts(message)]
    held = {*positions, *(one.id for message in row for one in said_prompts(message))}
    results = {message.tool_call_id for message in row if isinstance(message, ToolMessage)}
    out: list[Message] = []
    for index, message in enumerate(history):
        if message.id in held or _answers(message, results):
            continue
        if isinstance(message, UserMessage) and message.id not in named:
            if index < last:
                continue
            if not _is_delivery(message):
                said = prompts.get(message.id) or _shown(message)
                stored = next((one for one in later if is_copied_prompt(said, one)), None)
                if stored is not None:
                    later.remove(stored)
                    continue
                copied = next((one for one in posted if _copies_logged(said, one)), None)
                if copied is not None:
                    posted.remove(copied)
                    continue
        out.append(message)
    return out


def _is_delivery(message: Message) -> bool:
    """Whether its id tells ``message``, whose words another tool can have enqueued too."""
    return isinstance((message.metadata or {}).get(Delivery.KEY), Delivery)


def _copies_logged(said: SaidPrompt, logged: SaidPrompt) -> bool:
    """Whether ``said`` is the ``logged`` prompt, whose log may lack the files sent as bytes."""
    if said.files is not None and logged.files is not None and logged.files <= said.files:
        said = replace(said, files=logged.files)
    return is_copied_prompt(said, logged)


def _shown(message: UserMessage) -> SaidPrompt:
    """What a dump of a prompt says, which may have lost the files that went with its text."""
    said = said_prompts(message)[0]
    return replace(said, files=None) if said.text else said


def _end_of_step(row: Sequence[Message], end: int) -> int:
    """Past what a history to ``end`` leaves out: a note after a text only if no answer follows."""
    noted = own = end
    while noted < len(row) and (_goes_along(row[noted]) or _is_note(row[noted])):
        noted += 1
    while own < noted and _goes_along(row[own]):
        own += 1
    answered = noted < len(row) and not isinstance(row[noted], UserMessage)
    return own if answered and not isinstance(row[end - 1], ToolMessage) else noted


def _is_note(message: Message) -> bool:
    return (
        isinstance(message, ActivityMessage)
        and message.activity_type == ENQUEUED_MESSAGES_ACTIVITY_TYPE
    )


def _goes_along(message: Message) -> bool:
    """Whether the history never holds ``message``: a tool's own, or a cleaned file's record."""
    if isinstance(message, ActivityMessage):
        return message.activity_type == STRIPPED_FILE_ACTIVITY_TYPE
    return is_sent_by_tool(message)


__all__ = ["full_transcript"]
