from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


async def test_what_a_run_was_posted_with_its_prompts_is_not_stored_as_its_answer() -> None:
    played = _Played(keep=4)
    await played.run("r0", None, "u1", "Done")
    await played.run("r1", "r0", "ALL u1 u3", "A1 KILLED")

    await played.run("r2", "r1", "u4", "A2")

    assert played.told() == "u1 Done u1 u3 A1 u4 A2"


async def test_a_saved_prompt_asked_again_after_a_killed_run_takes_no_older_answer_along() -> None:
    played = _Played(keep=4)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "FAIL")
    await played.run("r2", "r1", "u4", "Done")
    await played.run("r3", "r2", "ALL u2", "send Done KILLED")

    await played.run("r4", "r3", "u4", "A4")

    assert played.told() == "u1 A0 u2 u4 A4"
