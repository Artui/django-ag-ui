from __future__ import annotations

import pytest
from ag_ui.core import ActivityMessage, UserMessage

from django_ag_ui.agent.with_settled_notes import with_settled_notes
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("keep", [None, 1, 4])
async def test_a_note_of_a_failed_run_is_added_to_a_thread_posted_whole(
    keep: int | None, kills: bool
) -> None:
    played = _Played(kills=kills, keep=keep)
    await played.run("r0", None, "u1", "send A0")
    await played.run("r1", "r0", "u2", "send FAIL KILLED")
    await played.run("r2", "r1", "ALL u3", "A2 KILLED")

    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == "u1 r0-c1 =r0-c1 +r0-c1 A0 u2 r1-c1 =r1-c1 +r1-c1 u3 A2 u4 Done"


@pytest.mark.parametrize("keep", [None, 1, 4])
async def test_nor_is_one_of_a_killed_run_beside_a_branch_that_was_saved(
    keep: int | None,
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "send A0")
    await played.run("r1", "r0", "u2", "send A1 KILLED")
    await played.run("r2", "r0", "u5", "send A2")
    await played.run("r3", "r1", "ALL u3", "A3 KILLED")

    await played.run("r4", "r3", "u4", "Done")

    assert played.told() == "u1 r0-c1 =r0-c1 +r0-c1 A0 u2 r1-c1 =r1-c1 A1 u3 A3 u4 Done"


def test_a_note_that_follows_no_message_is_left_out() -> None:
    note = ActivityMessage(
        id="note", activity_type=ENQUEUED_MESSAGES_ACTIVITY_TYPE, content={"messages": []}
    )
    prompt = UserMessage(id="u1", content="u1")

    assert with_settled_notes([prompt], [note, prompt]) == [prompt]
