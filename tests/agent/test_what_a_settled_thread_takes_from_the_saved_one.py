from __future__ import annotations

import base64
from collections.abc import Collection, Sequence
from typing import Any

import pytest
from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    ImagePart,
    InputContentDataSource,
    Message,
    ReasoningMessage,
    TextInputContent,
    UserMessage,
)

from django_ag_ui.agent.logged_steps import logged_steps
from django_ag_ui.agent.settled_thread import settled_thread
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE

_PICTURE = ImagePart(
    source=InputContentDataSource(value=base64.b64encode(b"one").decode(), mime_type="image/png")
)
_U1, _U2, _LAST = (UserMessage(id=name, content=name) for name in ("u1", "u2", "last"))
_A1, _EXTRA = (AssistantMessage(id=name, content=name) for name in ("a1", "extra"))
_THOUGHT = ReasoningMessage(id="thought", content="thought")
_NOTE = ActivityMessage(
    id="note", activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE, content={"messages": []}
)
_OF_A_SUBAGENT = AssistantMessage(id="sub", content="sub", subagent_run_id="r1-sub")
_REWORDED = UserMessage(id="u1", content="reworded")
_ILLUSTRATED = UserMessage(id="u2", content=[TextInputContent(text="u2"), _PICTURE])


def _settled(
    thread: Sequence[Message],
    row: Sequence[Message],
    *,
    follows_row: bool = True,
    asked: Collection[str] = (),
    left: Sequence[Message] = (),
    told: Sequence[Message] = (),
    answered: bool = True,
) -> list[tuple[str, Any]]:
    """What is stored of a run that began on ``thread`` and one more prompt."""
    copy = ThreadBeforeRun.entry([*thread, _LAST])["value"]
    events = [
        {"type": "TEXT_MESSAGE_START", "messageId": "answer", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "answer", "delta": "Done"},
        {"type": "TEXT_MESSAGE_END", "messageId": "answer"},
    ]
    logged = LoggedThread(
        run_id="r2",
        before=tuple(copy["messages"]),
        cut=copy["cut"],
        turn=frozenset({"last"}),
        queued={},
        earlier=(),
        left=frozenset(message.id for message in left),
        edited=frozenset(),
        removed=frozenset(),
        noted=(),
        follows_row=follows_row,
        continues_row=False,
        transcript=logged_steps(events if answered else []),
    )
    settled, _ = settled_thread(
        logged,
        row,
        told=told,
        made=[],
        waiting=(),
        asked=asked,
        posted=[],
        compacted=False,
    )
    end = ["last", "answer"] if answered else ["last"]
    assert [message.id for message in settled[-len(end) :]] == end
    return [(message.id, message.content) for message in settled[: -len(end)]]


def _as(*messages: Message) -> list[tuple[str, Any]]:
    return [(message.id, message.content) for message in messages]


_SWAPPED = UserMessage(id="a1", content="swapped")
_ANSWERED = AssistantMessage(id="u1", content="swapped")


@pytest.mark.parametrize(
    ("thread", "row", "follows_row", "stored"),
    [
        pytest.param(
            [_U1], [_EXTRA, _REWORDED], True, [_EXTRA, _REWORDED], id="reworded-after-an-added-one"
        ),
        pytest.param(
            [_U1, _THOUGHT, _A1, _U2], [_U1, _U2], True, [_U1, _U2], id="a-thought-of-what-went"
        ),
        pytest.param(
            [_U1, _NOTE, _A1, _U2], [_U1, _U2], True, [_U1, _NOTE, _U2], id="a-note-after-one-kept"
        ),
        pytest.param([_U1], [_U1, _EXTRA, _LAST], False, [_U1], id="on-another-branch"),
        pytest.param([_U1, _OF_A_SUBAGENT, _A1], [], False, [_U1, _A1], id="said-by-a-subagent"),
        pytest.param([_U1, _A1], [_U1, _SWAPPED], False, [_U1, _SWAPPED], id="now-a-prompt"),
        pytest.param([_U1], [_ANSWERED], False, [_ANSWERED], id="a-prompt-no-more"),
        pytest.param(
            [_U1, _U2], [_U1, _ILLUSTRATED], False, [_U1, _U2], id="saved-by-another-with-a-file"
        ),
    ],
)
def test_what_a_host_changed_is_stored_as_the_saved_thread_has_it(
    thread: list[Message], row: list[Message], follows_row: bool, stored: list[Message]
) -> None:
    assert _settled(thread, row, follows_row=follows_row) == _as(*stored)


def test_a_prompt_of_another_branch_is_not_stored_twice_where_a_host_moved_it() -> None:
    edited = UserMessage(id="u2", content="edited")

    assert _settled([_U1, edited], [_U2, _U1], follows_row=False) == _as(_U1, edited)


def test_what_a_host_added_after_a_prompt_that_was_compacted_away_is_stored() -> None:
    row = [_U1, _U2, _EXTRA, _A1]

    assert _settled([_U1, _A1], row, asked={"u2"}) == _as(_U1, _EXTRA, _A1)


@pytest.mark.parametrize("asked", [set(), {"u1"}])
def test_a_prompt_whose_file_is_lost_keeps_its_place_only_where_the_model_was_asked_it(
    asked: set[str],
) -> None:
    lost = UserMessage(id="u1", content=[_PICTURE])

    settled = _settled([lost, _A1], [], follows_row=False, asked=asked)

    assert settled == [*[(name, "") for name in asked], *_as(_A1)]


@pytest.mark.parametrize("read", [True, False])
def test_a_note_in_the_answer_of_a_prompt_sent_again_stays_with_a_step_that_is_read(
    read: bool,
) -> None:
    told = [_A1] if read else []

    settled = _settled([_U1, _A1, _NOTE], [], follows_row=False, left=[_A1, _NOTE], told=told)

    assert settled == _as(_U1, *([_A1, _NOTE] if read else []))


def test_a_run_that_was_killed_before_it_said_anything_is_stored_with_its_prompt() -> None:
    assert _settled([_U1, _A1], [_U1, _A1], answered=False) == _as(_U1, _A1)
