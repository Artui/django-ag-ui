from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ag_ui.core import Message, UserMessage
from pydantic_ai.messages import ModelMessage

from django_ag_ui.agent.run_transcript import RunTranscript


@dataclass(frozen=True)
class LoggedThread:
    """What the log of an unsaved run holds: the thread it began on, and what it streamed."""

    run_id: str
    before: tuple[dict[str, Any], ...]
    """The thread with the run's own new turn; a prompt that was only a file has just its id."""
    cut: Mapping[str, str]
    """The digest of each message of ``before`` that lost its file bytes, by id."""
    turn: frozenset[str]
    """The ids of the messages that the client posted to the run."""
    queued: Mapping[str, UserMessage]
    """The prompts a worker got with their files, by id: the run's, and older ones it lost."""
    earlier: tuple[ModelMessage, ...]
    """What unsaved runs before it hold of prompts that no other copy has the files of."""
    left: frozenset[str]
    """The ids of the steps in ``before`` that answered a prompt the run was then sent again."""
    edited: frozenset[str]
    """The ids of the prompts of ``before`` that an earlier run was sent with new text."""
    removed: frozenset[str]
    """The ids of the notes and the reasoning that a host took out of the thread."""
    noted: tuple[Message, ...]
    """What killed runs before it streamed, where a client that posts no notes sent their steps."""
    follows_row: bool
    """Whether the run went on from the one that last saved the thread."""
    continues_row: bool
    """Whether what the thread has beside a prompt sent again is a host's, not another branch's."""
    transcript: RunTranscript


__all__ = ["LoggedThread"]
