from __future__ import annotations

from collections.abc import Callable

import pytest
from asgiref.sync import sync_to_async
from django.core.management import call_command
from django_spec_agents.contrib.store.models import StoredRunLog

from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played, _saves_no_start
from tests.agent.test_a_picture_goes_with_the_prompt_it_answered import _painted
from tests.agent.without_thread_copies import without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)


def _refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def entry(messages: object) -> dict[str, object]:
        raise RuntimeError("no copy")

    monkeypatch.setattr(ThreadBeforeRun, "entry", entry)


async def _two_killed_and_another_branch(second: str, keep: int | None) -> _Played:
    """Two killed runs, a run of another branch that stores its thread, then the second again."""
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", second, "note A1 KILLED")
    await played.run("r2", "r1", "u3", "note A2 KILLED")
    await played.run("r3", "r0", "u4", "A3")
    await played.run("r4", "r2", "u5", "Done")
    return played


_LAST = "u3 r2-c1 =r2-c1 A2 u5 Done"


@pytest.mark.parametrize("without_copy", [without_thread_copies, _refused], ids=["old", "refused"])
@pytest.mark.parametrize(
    ("keep", "earlier"),
    [(None, "u2 r1-c1 =r1-c1 A1 "), (1, "")],
    ids=["not-compacted", "compacted"],
)
async def test_without_a_copy_the_turn_of_an_earlier_killed_run_goes_once_compacted(
    without_copy: Callable[[pytest.MonkeyPatch], None],
    keep: int | None,
    earlier: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    without_copy(monkeypatch)

    played = await _two_killed_and_another_branch("u2", keep)

    assert played.told() == f"u1 A0 {earlier}{_LAST}"


async def test_with_an_old_log_one_killed_run_after_a_failed_one_loses_a_stored_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    without_thread_copies(monkeypatch)
    played = _Played()
    await played.run("r0", None, "u1", "note FAIL")
    await played.run("r1", "r0", "u2", "note A1 KILLED")
    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 r0-c1 u2 r1-c1 =r1-c1 A1 u3 Done"


async def test_a_killed_run_that_was_sent_nothing_keeps_the_calls_of_the_killed_run_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _refused(monkeypatch)
    _saves_no_start(monkeypatch)
    played = _Played(keep=2)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u2", "note FAIL KILLED")
    await played.run("r2", "r1", "", "draw FAIL KILLED")
    await played.run("r3", "r2", "", "Done")

    assert played.told() == "u1 r0-c1 =r0-c1 A0 r1-c1 =r1-c1 r2-c1 =r2-c1 Done"


@pytest.mark.parametrize(
    ("second", "left"),
    [("u2", "u2 "), ("u2@", "u2@ "), ("u2!", "u2 "), ("u2#", "")],
    ids=["text", "a-link", "a-file-beside-a-text", "a-file-alone"],
)
async def test_a_copy_that_lacks_a_file_is_used_without_it(second: str, left: str) -> None:
    played = await _two_killed_and_another_branch(second, 1)

    assert played.told() == f"u1 A0 {left}r1-c1 =r1-c1 A1 {_LAST}"


@pytest.mark.parametrize("branched", [True, False], ids=["another-branch", "one-branch"])
async def test_a_picture_the_model_made_goes_with_a_copy_that_lacks_it(branched: bool) -> None:
    played = _painted(logs=True)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "paint A1 KILLED")
    await played.run("r2", "r1", "u3", "A2 KILLED")
    if branched:
        await played.run("r3", "r0", "u4", "A3")
    await played.run("r4", "r2", "u5", "Done")

    said = [m.get("activityType") or m.get("content") for m in played.thread]
    picture = [] if branched else ["pydantic_ai_file"]
    assert said == ["u1", "A0", "u2", *picture, "A1", "u3", "A2", "u5", "Done"]


async def _prune() -> int:
    """Run the command an upgrade asks for, and count the logs it leaves."""
    await sync_to_async(call_command)("agent_store_prune_run_logs", older_than="0h", verbosity=0)
    return await StoredRunLog.objects.acount()


def _refused_with_no_start(monkeypatch: pytest.MonkeyPatch) -> None:
    _refused(monkeypatch)
    _saves_no_start(monkeypatch)


@pytest.mark.parametrize(
    "without_copy", [without_thread_copies, _refused_with_no_start], ids=["old", "refused"]
)
@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize("pruned", ["never", "before-the-resume", "after-the-resume"])
async def test_an_edit_of_a_killed_runs_prompt_is_refused_once_compacted_pruned_or_not(
    without_copy: Callable[[pytest.MonkeyPatch], None], pruned: str, keep: int
) -> None:
    played = _Played(keep=keep)
    with pytest.MonkeyPatch.context() as without:
        without_copy(without)
        await played.run("r0", None, "u1", "A0")
        await played.run("r1", "r0", "u2", "note A1 KILLED")
        await played.run("r2", "r1", "u3", "A2 KILLED")
        if pruned == "before-the-resume":
            await _prune()
        await played.run("r3", "r2", "u4", "A3")
    if pruned == "after-the-resume":
        await _prune()
    before = played.told()

    with pytest.raises(AssertionError, match="Message u3 was compacted out of the history"):
        await played.run("r4", "r1", "u3*", "A4")
    assert played.told() == before


async def test_an_edit_of_a_killed_run_that_called_a_tool_runs_where_the_logs_went_first() -> None:
    played = _Played(keep=2)
    with pytest.MonkeyPatch.context() as older:
        without_thread_copies(older)
        await played.run("r0", None, "u1", "A0")
        await played.run("r1", "r0", "u2", "note note A1 KILLED")
        await played.run("r2", "r1", "u3", "note A2 KILLED")
    assert await _prune() == 0
    await played.run("r3", "r2", "u4", "note note A3")

    await played.run("r4", "r1", "u3*", "A4")

    assert played.told().endswith("u3* A4")


async def test_after_the_prune_a_compacted_killed_run_loses_its_own_prompt_too() -> None:
    played = _Played(keep=1)
    with pytest.MonkeyPatch.context() as older:
        without_thread_copies(older)
        await played.run("r0", None, "u1", "A0")
        await played.run("r1", "r0", "u2", "note A1 KILLED")
        await played.run("r2", "r1", "u3", "note A2 KILLED")
    assert await _prune() == 0

    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == "u1 A0 r2-c1 =r2-c1 A2 u4 Done"


@pytest.mark.parametrize("ends", ["Done", "Done KILLED"], ids=["saved", "killed"])
@pytest.mark.parametrize("keep", [None, 1])
async def test_a_thread_that_waited_through_the_upgrade_is_whole_once_it_is_answered(
    keep: int | None, ends: str
) -> None:
    played = _Played(keep=keep)
    with pytest.MonkeyPatch.context() as older:
        without_thread_copies(older)
        await played.run("r0", None, "u1", "A0")
        await played.run("r1", "r0", "u2", "note A1 KILLED")
        await played.run("r2", "r1", "u3", "note ask")
    assert await _prune() == 3

    await played.run("r3", "r2", "r2-c2?", ends)
    await played.run("r4", "r3", "u4", "Bye")

    turns = "u1 A0 u2 r1-c1 =r1-c1 A1 u3 r2-c1 =r2-c1 r2-c2 =r2-c2 Done u4 Bye"
    assert played.told() == turns
