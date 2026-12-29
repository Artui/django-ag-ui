from __future__ import annotations

from typing import Any

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _with_a_prompt_ahead_of_u2(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    at = next(at for at, one in enumerate(held) if one.get("metadata") == {"m": "u2"})
    added = {"id": "host", "role": "user", "content": "host", "metadata": {"m": "host"}}
    return [*held[:at], added, *held[at:]]


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize(("new", "keep"), [("", 1), ("", 2), (" u3", 1), (" u3", 2), (" u3", 4)])
async def test_a_prompt_added_ahead_of_one_a_killed_run_had_edited_stays(
    new: str, keep: int, kills: bool
) -> None:
    played = _Played(kills=kills, keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", f"u2*{new}", "draw A2 KILLED")
    await played.host(_with_a_prompt_ahead_of_u2)

    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == f"u1 A0 host u2*{new} r2-c1 =r2-c1 A2 u4 Done"


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_a_prompt_added_ahead_of_one_that_a_second_killed_run_edited_stays(
    kills: bool,
) -> None:
    played = _Played(kills=kills, keep=1)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", "u3", "draw A2 KILLED")
    await played.run("r3", "r2", "u2*", "draw A3 KILLED")
    await played.host(_with_a_prompt_ahead_of_u2)

    await played.run("r4", "r3", "u4", "Done")

    assert played.told() == "u1 A0 host u2* r3-c1 =r3-c1 A3 u4 Done"


@pytest.mark.parametrize(
    ("kills", "added"), [(False, ""), (True, "host ")], ids=["saved", "killed"]
)
@pytest.mark.parametrize("sent", ["u2", "u2*"])
async def test_only_a_killed_run_keeps_a_prompt_added_ahead_of_it_before_it_began(
    sent: str, kills: bool, added: str
) -> None:
    played = _Played(kills=kills, keep=1)
    await played.run("r0", None, "u1! u2", "send draw A0")
    await played.host(_with_a_prompt_ahead_of_u2)
    await played.run("r1", "r0", sent, "draw A1 KILLED")

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == f"u1! {added}{sent} r1-c1 =r1-c1 A1 u3 Done"


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_a_prompt_added_between_two_killed_runs_ahead_of_one_the_first_edited_stays(
    kills: bool,
) -> None:
    played = _Played(kills=kills, keep=3)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", "u2*", "think A2 KILLED")
    await played.host(_with_a_prompt_ahead_of_u2)
    await played.run("r3", "r2", "u3", "A3 KILLED")

    await played.run("r4", "r3", "u4", "Done")

    assert played.told() == "u1 A0 host u2* thought A2 u3 A3 u4 Done"


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
async def test_a_prompt_added_before_a_run_that_was_not_compacted_goes_with_the_edit(
    kills: bool,
) -> None:
    played = _Played(kills=kills)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.host(_with_a_prompt_ahead_of_u2)
    await played.run("r2", "r1", "u2*", "A2 KILLED")

    await played.run("r3", "r2", "u3", "Done")

    assert played.told() == "u1 A0 u2* A2 u3 Done"


def _with_a_prompt_first(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": "host", "role": "user", "content": "host", "metadata": {"m": "host"}}, *held]


@pytest.mark.parametrize(
    ("kills", "added"), [(False, ""), (True, "host ")], ids=["saved", "killed"]
)
@pytest.mark.parametrize("sent", ["u2", "u2*"])
async def test_only_a_killed_run_keeps_a_prompt_added_to_a_whole_thread_ahead_of_a_turn_before_it(
    sent: str, kills: bool, added: str
) -> None:
    played = _Played(kills=kills)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u2", "draw A1")
    await played.host(_with_a_prompt_first)
    await played.run("r2", "r1", sent, "A2 KILLED")

    await played.run("r3", "r2", "u3", "Done")

    assert played.told() == f"{added}u1 r0-c1 =r0-c1 A0 {sent} A2 u3 Done"


def _reworded(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    changed = {"content": "as the host put it"}
    return [m | changed if m.get("metadata") == {"m": "u2"} else m for m in held]


@pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize(("again", "read"), [("u2", "u2"), ("u2*", "u2 edited")])
async def test_only_a_killed_run_keeps_the_words_a_host_gave_a_prompt_before_it_began(
    again: str, read: str, kills: bool
) -> None:
    played = _Played(kills=kills, keep=3)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", again, "A2")
    await played.host(_reworded)
    await played.run("r3", "r2", "u3", "draw A3 KILLED")

    await played.run("r4", "r3", "u4", "Done")

    said = [m["content"] for m in played.thread if m.get("metadata") == {"m": "u2"}]
    assert said == (["as the host put it"] if kills else [read])
