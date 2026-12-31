from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


async def _begun(*, logs: bool = True) -> _Played:
    played = _Played(logs=logs)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "ask")
    return played


async def _stored(played: _Played) -> str:
    kept: list[dict[str, object]] = []
    await played.host(lambda messages: kept.extend(messages) or messages)
    ids = [m["id"] for m in kept if m["role"] == "user"]
    return " ".join(str(one) for one in ids)


@pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])
@pytest.mark.parametrize(
    ("posted", "left"), [("u3", "u1 u2 u3"), ("u2*", "u1 u2")], ids=["new", "edit"]
)
async def test_the_stored_turns_stay_when_it_is_killed(posted: str, left: str, logs: bool) -> None:
    played = await _begun(logs=logs)

    await played.run("r2", None, posted, "send A2 KILLED")

    assert await _stored(played) == left


async def test_the_prompt_is_added_to_the_thread_when_it_ends() -> None:
    played = await _begun()

    await played.run("r2", None, "u3", "send A2")

    assert await _stored(played) == "u1 u2 u3"


async def test_a_resume_of_it_stores_its_turn_and_steps() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "send A2 KILLED")

    await played.run("r3", "r2", "u4", "A3")

    assert played.told() == "u1 A0 u2 r1-c1 u3 r2-c1 =r2-c1 +r2-c1 A2 u4 A3"


async def test_an_edit_of_the_first_prompt_leaves_the_stored_turns_as_it_starts() -> None:
    played = await _begun()

    await played.run("r2", None, "u1*", "send A2 KILLED")

    assert await _stored(played) == "u1"


async def test_a_thread_posted_without_the_prompt_a_host_put_ahead_is_saved_as_it_starts() -> None:
    played = _Played(logs=False)
    await played.run("r0", None, "u1", "A0")
    asked = {"id": "host", "role": "user", "content": "host"}
    await played.host(lambda messages: [asked, *messages])

    await played.run("r1", "r0", "ALL u2", "send A1 KILLED")

    assert await _stored(played) == "u1 u2"


async def test_an_edit_of_a_first_prompt_behind_an_activity_is_stored_as_it_starts() -> None:
    played = _Played(logs=False)
    await played.run("r0", None, "u1", "A0")
    card = {"id": "card", "role": "activity", "activityType": "chart", "content": {}}
    await played.host(lambda messages: [card, *messages])

    await played.run("r1", None, "u1*", "note A1 KILLED")

    held = (await played._player._stored())["thread"]
    assert [m["content"] for m in held if m["role"] == "user"] == ["u1 edited"]
