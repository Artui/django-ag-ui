from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.models import StoredRunEvent

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [None, 1])
async def test_a_killed_run_keeps_its_notes_where_the_log_of_the_run_before_is_gone(
    keep: int | None,
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "think send A0")
    await played.run("r1", "r0", "u2", "think send A1 KILLED")
    await StoredRunEvent.objects.filter(log__run_id="r0").adelete()

    await played.run("r2", "r1", "u3", "Done")

    turns = [f"u{at} thought r{at - 1}-c1 =r{at - 1}-c1 +r{at - 1}-c1 A{at - 1}" for at in (1, 2)]
    assert played.told() == " ".join([*turns, "u3 Done"])


async def test_an_edit_sent_to_a_killed_run_whose_log_is_gone_still_stays() -> None:
    played = _Played()
    await played.run("r0", None, "u1 u2", "A0")
    await played.run("r1", "r0", "u2*", "A1 KILLED")
    await played.run("r2", "r1", "u3", "A2 KILLED")
    await StoredRunEvent.objects.filter(log__run_id="r1").adelete()

    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == "u1 u2* A1 u3 A2 u4 Done"


@pytest.mark.parametrize(
    ("logged", "stored"),
    [("Ans", "Answer"), ("Answer", "Answer"), ("", "Answer"), ("Other", "Answer Other")],
    ids=["its-start", "all-of-it", "nothing", "a-later-answer"],
)
async def test_an_answer_whose_end_never_reached_the_log_is_stored_whole_and_once(
    logged: str, stored: str
) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw Answer KILLED")
    events = StoredRunEvent.objects.filter(log__run_id="r1", event__type="TEXT_MESSAGE_CONTENT")
    async for entry in events:
        if logged:
            entry.event["delta"] = logged
            await entry.asave()
        else:
            await entry.adelete()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == f"u1 A0 u2 r1-c1 =r1-c1 {stored} u3 Done"


async def test_what_the_logged_copy_has_of_a_subagent_or_as_a_bare_id_is_not_stored() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    said = {"role": "assistant", "content": "from a subagent"}
    extra: list[dict[str, Any]] = [{"id": "sub", "subagentRunId": "s1", **said}, {"id": "bare"}]
    async for entry in StoredRunEvent.objects.filter(event__name="ag_ui.thread_before_run"):
        entry.event["value"]["messages"][:0] = extra
        await entry.asave()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"


async def test_a_whole_thread_posted_after_two_killed_branches_lacks_the_note_of_its_own() -> None:
    # A known limit: the client that posts the whole thread does not send the note back.
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "send A1 KILLED")
    await played.run("r2", "r0", "u5", "send A1 KILLED")
    await played.run("r3", "r1", "ALL u3", "A3 KILLED")

    await played.run("r4", "r3", "u4", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 A1 u3 A3 u4 Done"
