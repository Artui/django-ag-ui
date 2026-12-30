from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played, _saves_no_start

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize(
    ("prompt", "started", "stored"),
    [("u2#", True, "u2# "), ("u2#", False, ""), ("u2", True, "u2 ")],
    ids=["file", "file-in-no-store", "text"],
)
async def test_a_prompt_asked_again_to_a_second_killed_run_loses_its_first_answer(
    prompt: str, started: bool, stored: str, keep: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not started:
        _saves_no_start(monkeypatch)
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", prompt, "draw A1 KILLED")
    await played.run("r2", "r1", prompt, "draw A2 KILLED")

    await played.run("r3", "r2", "u3", "Done")

    assert played.told() == f"u1 A0 {stored}r2-c1 =r2-c1 A2 u3 Done"


@pytest.mark.parametrize(
    ("after", "stored"),
    [(None, "u1"), (0, "u1 Host"), (5, "u1")],
    ids=["no-host", "a-host-ahead-of-the-old-turn", "a-host-after-it"],
)
async def test_a_prompt_edited_past_a_later_turn_drops_that_turn_and_its_first_answer(
    after: int | None, stored: str
) -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u1 u2", "draw A0")
    await played.run("r1", "r0", "u3 u9", "ask")
    if after is not None:
        said = {"id": "host", "role": "assistant", "content": "Host"}
        await played.host(lambda held: [*held[: after + 1], said, *held[after + 1 :]])
    await played.run("r2", "r1", "r1-c1? u4", "A2 KILLED")
    await played.run("r3", "r2", "u2*", "A3 KILLED")
    await played.run("r4", "r3", "u2 u7", "A4 KILLED")

    await played.run("r5", "r4", "u8", "Done")

    assert played.told() == f"{stored} u2 u7 A4 u8 Done"
