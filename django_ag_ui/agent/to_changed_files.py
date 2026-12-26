from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.types.said_prompt import SaidPrompt


def to_changed_files(
    row: Sequence[Message],
    history: Sequence[ModelMessage],
    *,
    posted: Iterable[Message] = (),
    sent: Callable[[ModelMessage], Iterable[str]],
    dump: Callable[[Sequence[ModelMessage]], Sequence[Message]],
) -> list[Message]:
    """``row`` up to the prompt of another branch: one that ``history`` holds with other files."""
    read: dict[str, UserMessage] = {}
    without_id = [one for message in posted for one in said_prompts(message)]
    for message in history:
        files, name = frozenset(sent(message)), get_ui_message_id(message)
        dumped = OutcomeAGUIAdapter.dump_messages([message])
        said = [one for prompt in dumped for one in said_prompts(prompt)]
        without_id += [one for one in said if one.id != name]
        holds_what_was_sent = files == frozenset().union(*map(_files, said))
        if holds_what_was_sent:
            read |= {one.id: one for one in dump([message]) if isinstance(one, UserMessage)}
    for index, message in enumerate(row):
        shown = _as_read(message, read.get(message.id), without_id)
        if shown is not message:
            return [*row[:index], shown]
    return list(row)


def _as_read(
    stored: Message, read: UserMessage | None, without_id: Iterable[SaidPrompt]
) -> Message:
    if read is None or not isinstance(stored, UserMessage):
        return stored
    (shown,), (meant,) = said_prompts(stored), said_prompts(read)
    if shown.text != meant.text or _files(shown) == _files(meant):
        return stored
    sent_again = any(shown.text == o.text and _files(shown) <= _files(o) for o in without_id)
    return stored if sent_again else read


def _files(said: SaidPrompt) -> frozenset[str]:
    return said.files or frozenset()


__all__ = ["to_changed_files"]
