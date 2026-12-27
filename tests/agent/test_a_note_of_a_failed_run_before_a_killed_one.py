from __future__ import annotations

from typing import Any

import pytest

from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _copying,
    _sliding,
    _summarizing,
    _Thread,
    _thread,
)
from tests.agent.test_resumed_history_through_the_view import _assert_no_id_twice, _user

pytestmark = pytest.mark.django_db(transaction=True)

_NOTE = "note: a note"


def _stored(thread: _Thread) -> list[str]:
    """The whole stored thread in short, a tool's message by its own words."""
    _assert_no_id_twice(thread.row)
    out: list[str] = []
    for message in thread.row:
        if message["role"] == "user":
            out.append(f"{message['id']}: {message['content']}")
        elif message["role"] == "tool":
            out.append(f"result {message['toolCallId']}")
        elif message["role"] == "activity":
            assert message["activityType"] == ENQUEUED_MESSAGES_ACTIVITY_TYPE
            out += [f"note: {entry['content']}" for entry in message["content"]["messages"]]
        else:
            out += [f"call {call['id']}" for call in message.get("toolCalls") or ()]
            out += [message["content"]] if message.get("content") else []
    return out


@pytest.mark.parametrize("keep", [1, 3])
@pytest.mark.parametrize("strategy", [_sliding, _summarizing, _copying])
@pytest.mark.parametrize("killed", [("m3",), ("m3", "m4")], ids=["one-killed", "two-killed"])
async def test_the_note_stays_in_its_turn_where_the_next_run_was_killed(
    killed: tuple[str, ...], strategy: Any, keep: int
) -> None:
    thread = await _thread("noted", strategy(keep))
    await thread.turn("m1", notes=[])
    # The run is saved without its note, which goes to the model with the next prompt.
    await thread.turn("m2", source="m1", notes=[["a note"]], fails=True)
    noted = ["m1: m1", "Answer 1.", "m2: m2", "call c1", "result c1"]
    assert _stored(thread) == noted
    source, turns = "m2", []
    for answer, name in enumerate(killed, 4):
        await thread.turn(name, source=source, notes=[], killed=True)
        source, turns = name, [*turns, f"{name}: {name}", f"Answer {answer}."]

    await thread.turn("z", source=source, notes=[])

    assert _stored(thread) == [*noted, _NOTE, *turns, "z: z", f"Answer {4 + len(killed)}."]


async def test_the_note_is_not_taken_for_an_earlier_one_of_the_same_words() -> None:
    thread = await _thread("noted-twice", _summarizing())
    await thread.turn("m1", notes=[["a note"]])
    await thread.turn("m2", source="m1", notes=[["a note"]], fails=True)
    await thread.turn("m3", source="m2", notes=[], killed=True)

    await thread.turn("z", source="m3", notes=[])

    first = ["m1: m1", "call c1", "result c1", _NOTE, "Answer 2."]
    second = ["m2: m2", "call c2", "result c2", _NOTE, "m3: m3", "Answer 5."]
    assert _stored(thread) == [*first, *second, "z: z", "Answer 6."]


async def test_the_note_is_stored_where_a_compaction_in_the_killed_run_removed_it() -> None:
    thread = await _thread("note-removed", _sliding())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[["a note"]], fails=True)
    noted = _stored(thread)
    await thread.turn("m3", source="m2", killed=True)

    await thread.turn("z", source="m3", notes=[])

    turns = ["m3: m3", "call c2", "result c2", "Answer 5.", "z: z", "Answer 6."]
    assert _stored(thread) == [*noted, _NOTE, *turns]


async def test_the_note_goes_with_its_turn_where_the_killed_run_edited_that_prompt() -> None:
    thread = await _thread("note-of-an-edit", _copying())
    await thread.turn("m1", notes=[["a note"]], fails=True)
    posted = [_user("m1", "m1 edited"), _user("m2", "m2")]
    await thread.turn("m2", source="m1", posted=posted, notes=[], killed=True)

    await thread.turn("z", source="m2")

    turns = ["m1: m1 edited", "m2: m2", "Answer 3.", "z: z", "call c2", "result c2", "Answer 5."]
    assert _stored(thread) == turns


@pytest.mark.parametrize("posted", [["m3"], ["m3", "x"]], ids=["alone", "ahead-of-another"])
async def test_the_note_is_not_taken_for_a_prompt_of_the_same_words(posted: list[str]) -> None:
    thread = await _thread("noted-as-asked", _summarizing())
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[["m3"]], fails=True)
    prompts = [_user(name, name) for name in posted]
    await thread.turn("r3", source="m2", posted=prompts, notes=[], killed=True)

    await thread.turn("z", source="r3", notes=[])

    noted = ["m1: m1", "Answer 1.", "m2: m2", "call c1", "result c1", "note: m3"]
    asked = [f"{name}: {name}" for name in posted]
    assert _stored(thread) == [*noted, *asked, "Answer 4.", "z: z", "Answer 5."]
