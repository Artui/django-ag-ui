from __future__ import annotations

import pytest

from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)

_KEEPS = pytest.mark.parametrize("keep", [None, 1], ids=["whole", "compacted"])
_LOGS = pytest.mark.parametrize("logs", [True, False], ids=["logged", "unlogged"])


@_KEEPS
@_LOGS
@pytest.mark.parametrize(
    ("runs", "stored"),
    [
        pytest.param(
            [
                ("r0", None, "u1", "send ok"),
                ("r1", "r0", "u2", "think ok"),
                ("r2", "r1", "u3", "ok"),
                ("r3", "r1", "u4", "Done"),
            ],
            "u1 r0-c1 =r0-c1 +r0-c1 ok u2 thought ok u4 Done",
            id="where-every-answer-reads-the-same",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "send FAIL"),
                ("r2", "r1", "u3", "A2"),
                ("r3", "r1", "u4", "Done"),
            ],
            "u1 A0 u2 r1-c1 =r1-c1 +r1-c1 u4 Done",
            id="that-failed-after-its-tool-sent-a-note",
        ),
    ],
)
async def test_the_thread_ends_where_that_run_did(
    runs: list[tuple[str, str | None, str, str]], stored: str, logs: bool, keep: int | None
) -> None:
    played = _Played(keep=keep, logs=logs)

    for run in runs:
        await played.run(*run)

    assert played.told() == stored


@_KEEPS
@_LOGS
@pytest.mark.parametrize(
    ("runs", "stored"),
    [
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "A1"),
                ("r2", "r1", "u3", "A2"),
                ("r3", "r1", "u4", "Done"),
            ],
            "u1 A0 u2 A1 u4 Done",
            id="a-turn-after-it",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "ok"),
                ("r1", "r0", "u2", "same"),
                ("r2", "r0", "u3", "same"),
                ("r3", "r1", "u4", "Done"),
            ],
            "u1 ok u2 same u4 Done",
            id="another-branch-whose-answer-reads-the-same",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "send draw FAIL"),
                ("r2", "r1", "u3", "Done"),
            ],
            "u1 A0 u2 r1-c1 =r1-c1{logged} r1-c2 =r1-c2{unlogged} u3 Done",
            id="its-own-steps-once",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "ok"),
                ("r1", "r0", "u2", "think ok"),
                ("r2", "r1", "u3", "ok"),
                ("r3", "r1", "u4", "Done"),
            ],
            "u1 ok u2 thought ok u4 Done",
            id="a-turn-after-it-whose-answer-reads-the-same",
        ),
    ],
)
async def test_a_thread_the_release_before_saved_ends_where_that_run_did(
    runs: list[tuple[str, str | None, str, str]], stored: str, logs: bool, keep: int | None
) -> None:
    played = _Played(keep=keep, logs=logs)
    *before, last = runs
    for run in before:
        await played.run(*run)
        await played.host(lambda row: [m for m in row if m["role"] != "activity"])
    await saved_by_an_older_release()

    await played.run(*last)

    # Only a log places the note.
    places = (
        {"logged": " +r1-c1", "unlogged": ""} if logs else {"logged": "", "unlogged": " +r1-c1"}
    )
    assert played.told() == stored.format(**places)


@pytest.mark.parametrize(
    ("logs", "keep", "stored"),
    [
        (True, None, "u1 A0 u2 r1-c1 =r1-c1 r1-c2 =r1-c2 u3 A2 u4 Done"),
        (True, 1, "u1 A0 u2 r1-c1 =r1-c1 r1-c2 =r1-c2 u3 A2 u4 Done"),
        (False, None, "u1 A0 u2 r1-c1 =r1-c1 r1-c2 =r1-c2 u3 A2 u4 Done"),
        # Nothing holds the second prompt any more, but the history has the call it left open.
        (False, 1, "u1 A0 r1-c2 =r1-c2 u3 A2 u4 Done"),
    ],
    ids=["logged-whole", "logged-compacted", "unlogged-whole", "unlogged-compacted"],
)
async def test_a_run_keeps_its_turns_after_another_branch_was_sent_the_same_prompt(
    logs: bool, keep: int | None, stored: str
) -> None:
    played = _Played(keep=keep, logs=logs)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw ask")
    await played.run("r2", "r1", "r1-c2? u3", "A2")
    await played.run("r3", "r0", "u3", "A3")

    await played.run("r4", "r2", "u4", "Done")

    assert played.told() == stored


@_KEEPS
async def test_an_activity_stored_after_the_last_step_of_that_run_stays(keep: int | None) -> None:
    said = {"id": "v2", "role": "assistant", "content": "a chart"}
    chart = {"id": "v1", "role": "activity", "activityType": "chart", "content": {}}
    played = _Played(keep=keep, logs=False)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw FAIL")
    await played.host(lambda row: [*row, {**chart, "content": {"messages": [said]}}])
    await played.run("r2", "r1", "u3", "A2")

    await played.run("r3", "r1", "u4", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 +chart u4 Done"


@_KEEPS
async def test_a_call_answered_again_on_a_thread_the_release_before_saved_loses_its_first_answer(
    keep: int | None,
) -> None:
    played = _Played(keep=keep, logs=False)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw ask")
    await played.run("r2", "r1", "r1-c2?", "A2")
    await played.host(lambda row: [m for m in row if m["role"] != "activity"])
    await saved_by_an_older_release()

    await played.run("r3", "r1", "r1-c2?", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 r1-c2 =r1-c2 Done"
