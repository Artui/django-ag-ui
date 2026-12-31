from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step
from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played, _posted, _saves_no_start
from tests.agent.test_a_run_logs_the_thread_it_began_on import _posted as _posts
from tests.agent.test_a_stored_message_without_an_id_is_kept import _mount, _prompt, _said
from tests.agent.test_events_view import _events
from tests.authed_request_factory import authenticated_user

pytestmark = pytest.mark.django_db(transaction=True)

_Row = list[dict[str, Any]]
_BOTH = pytest.mark.parametrize("kills", [False, True], ids=["saved", "killed"])
_LOGS = pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])


async def _begun(**options: Any) -> _Played:
    played = _Played(**options)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    return played


async def _row(played: _Played) -> _Row:
    kept: _Row = []
    await played.host(lambda messages: kept.extend(messages) or messages)
    return kept


def _read(played: _Played) -> list[str]:
    """What the last request told the model."""
    return [said for _, said in played._player._read[-1]]


def _without(*texts: str) -> Callable[[_Row], _Row]:
    return lambda held: [message for message in held if message.get("content") not in texts]


def _reworded(text: str) -> Callable[[_Row], _Row]:
    return lambda held: [
        message | {"content": "new"} if message.get("content") == text else message
        for message in held
    ]


@_LOGS
async def test_the_turns_before_it_stay_and_the_model_reads_only_the_prompt(logs: bool) -> None:
    played = await _begun(logs=logs)

    await played.run("r2", None, "u3", "A2")

    assert played.told() == "u1 A0 u2 A1 u3 A2"
    assert _read(played) == ["u3"]


@_LOGS
async def test_so_they_do_after_each_post_of_the_turns_since(logs: bool) -> None:
    played = await _begun(logs=logs)
    await played.run("r2", None, "u3", "A2")

    await played.run("r3", "r2", "ALL u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u4 A3"
    assert _read(played) == ["u3", "A2", "u4"]

    await played.run("r4", "r3", "ALL u5", "A4")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u4 A3 u5 A4"
    assert _read(played) == ["u3", "A2", "u4", "A3", "u5"]
    ids = [message["id"] for message in await _row(played)]
    assert len(ids) == len({*ids})


async def test_a_client_that_only_posts_new_prompts_keeps_its_thread() -> None:
    played = _Played()
    for at in range(4):
        await played.run(f"r{at}", None, f"u{at}", f"A{at}")

    assert played.told() == "u0 A0 u1 A1 u2 A2 u3 A3"
    assert _read(played) == ["u3"]

    await played.run("r4", "r1", "ALL u4", "A4")

    assert played.told() == "u0 A0 u1 A1 u4 A4"


async def test_a_post_since_the_first_of_two_goes_on_from_there() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")
    await played.run("r3", None, "u4", "A3")

    await played.run("r4", "r2", "ALL u5", "A4")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u5 A4"


@pytest.mark.parametrize("posted", ["u3", "u3*"], ids=["again", "edited"])
async def test_the_prompt_sent_again_alone_replaces_only_its_own_turn(posted: str) -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")

    await played.run("r3", None, posted, "A3")

    assert played.told() == f"u1 A0 u2 A1 {posted} A3"
    assert len(_read(played)) == 1


@_LOGS
@_BOTH
async def test_a_resume_of_it_goes_on_from_the_whole_thread(kills: bool, logs: bool) -> None:
    played = await _begun(kills=kills, logs=logs)
    await played.run("r2", None, "u3", "send A2 KILLED")

    await played.run("r3", "r2", "u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u3 r2-c1 =r2-c1 +r2-c1 A2 u4 A3"
    assert "u1" not in _read(played)

    await played.run("r4", "r3", "ALL u5", "A4")

    # As in any thread, a killed run's note goes where no log names it as the client does.
    note = "" if kills and not logs else " +r2-c1"
    assert played.told() == f"u1 A0 u2 A1 u3 r2-c1 =r2-c1{note} A2 u4 A3 u5 A4"


@_BOTH
async def test_a_post_since_it_keeps_the_turns_where_it_was_killed(kills: bool) -> None:
    played = await _begun(kills=kills)
    await played.run("r2", None, "u3", "note A2 KILLED")

    await played.run("r3", "r2", "ALL u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u3 r2-c1 =r2-c1 A2 u4 A3"


@_BOTH
async def test_a_post_since_it_keeps_the_turns_only_where_something_of_it_was_stored(
    monkeypatch: pytest.MonkeyPatch, kills: bool
) -> None:
    played = await _begun(kills=kills)
    _saves_no_start(monkeypatch)
    await played.run("r2", None, "u3", "note A2 KILLED")

    await played.run("r3", "r2", "ALL u4", "A3")

    kept = "" if kills else "u1 A0 u2 A1 "
    assert played.told() == f"{kept}u3 r2-c1 =r2-c1 A2 u4 A3"


@_BOTH
async def test_the_log_says_where_it_began_where_its_start_was_not_stored(
    monkeypatch: pytest.MonkeyPatch, kills: bool
) -> None:
    played = await _begun(kills=kills)
    _saves_no_start(monkeypatch)
    await played.run("r2", None, "u3", "note A2 KILLED")
    await played.run("r3", "r2", "u4", "A3")

    await played.run("r4", "r3", "ALL u5", "A4")

    assert played.told() == "u1 A0 u2 A1 u3 r2-c1 =r2-c1 A2 u4 A3 u5 A4"


@_BOTH
@pytest.mark.parametrize("script", ["FAIL", "note FAIL"], ids=["at-once", "after-a-step"])
async def test_it_stays_after_the_turns_where_its_run_fails_and_is_stored(
    kills: bool, script: str
) -> None:
    played = await _begun(kills=kills)
    await played.run("r2", None, "u3", f"{script} KILLED")
    called = " r2-c1 =r2-c1" if "note" in script else ""

    await played.run("r3", "r2", "ALL u4", "A3")

    kept = "" if kills and not called else "u1 A0 u2 A1 "
    assert played.told() == f"{kept}u3{called} u4 A3"


@_BOTH
async def test_calls_pictures_and_notes_of_the_turns_before_stay(kills: bool) -> None:
    played = _Played(kills=kills)
    paints = Step("r0", None, kind="", posted=[], whole=False, script=["paint"], killed=False)
    played._player = _Player(Sequence("painted", None, [paints]), played.user)
    await played.run("r0", None, "u1", "think paint send A0")
    before = await _row(played)
    kinds = [message.get("activityType") for message in before if message["role"] == "activity"]
    assert len(kinds) == 3

    await played.run("r1", None, "u2", "note paint A1 KILLED")
    assert not any("painted by r0" in said for said in _read(played))
    await played.run("r2", "r1", "ALL u3", "A2")

    after = await _row(played)
    kept = [message for message in before if message.get("activityType") != SAVED_RUN_ACTIVITY_TYPE]
    assert after[: len(kept)] == kept
    ids = [message["id"] for message in after]
    assert len(ids) == len({*ids})
    assert [m["content"] for m in after if m["role"] == "user"] == ["u1", "u2", "u3"]


async def test_an_open_question_of_the_turns_before_stays() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "ask")

    await played.run("r1", None, "u2", "A1")

    assert played.told() == "u1 r0-c1 u2 A1"


@pytest.mark.parametrize("change", ["taken-out", "reworded"])
@_LOGS
async def test_what_a_host_changed_stays_so_where_a_run_before_it_is_resumed(
    change: str, logs: bool
) -> None:
    played = await _begun(logs=logs)
    await played.host(_without("A0") if change == "taken-out" else _reworded("A0"))
    await played.run("r2", None, "u3", "A2")

    await played.run("r3", "r1", "u4", "A3")

    left = "" if change == "taken-out" else " new"
    assert played.told() == f"u1{left} u2 A1 u4 A3"
    assert "A0" not in _read(played)


@pytest.mark.parametrize("keep", [None, 1, 2])
@pytest.mark.parametrize("gone", [("u1",), ("A0",), ("u1", "A0"), ("u2", "A1")])
async def test_a_change_ahead_of_it_sends_the_model_none_of_those_turns(
    gone: tuple[str, ...], keep: int | None
) -> None:
    played = await _begun(keep=keep)
    await played.run("r2", None, "u3", "note A2")
    await played.run("r3", "r2", "u4", "A3")
    await played.host(_without(*gone))

    await played.run("r4", "r3", "u5", "A4")

    left = " ".join(one for one in ("u1", "A0", "u2", "A1") if one not in gone)
    assert played.told() == f"{left} u3 r2-c1 =r2-c1 A2 u4 A3 u5 A4"
    read = " ".join(_read(played)).split()
    assert not {"u1", "A0", "u2", "A1", "new"} & {*read}


async def test_an_answer_taken_out_ahead_of_it_takes_out_none_that_reads_the_same() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "Done")
    await played.run("r1", None, "u2", "Done")
    dropped = (await _row(played))[1]["id"]
    await played.host(lambda held: [message for message in held if message["id"] != dropped])

    await played.run("r2", "r1", "u3", "A2")

    assert played.told() == "u1 u2 Done u3 A2"
    assert _read(played) == ["u2", "Done", "u3"]


@pytest.mark.parametrize("keep", [None, 1])
async def test_the_model_reads_no_turn_before_it_where_the_row_is_read(keep: int | None) -> None:
    played = await _begun(keep=keep)
    await played.run("r2", None, "u3", "note A2")
    await played.run("r3", "r2", "u4", "note note A3")
    await played.host(_reworded("A2"))

    await played.run("r4", "r3", "u4*", "A4")

    assert played.told() == "u1 A0 u2 A1 u3 r2-c1 =r2-c1 new u4* A4"
    assert not {"u1", "A0", "u2", "A1", "A2"} & {*_read(played)}


async def test_a_host_that_takes_the_prompt_out_leaves_the_turns_before_in_place() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")
    await played.host(_without("u3"))

    await played.run("r3", "r2", "u4", "A3")

    assert played.told() == "u1 A0 u2 A1 A2 u4 A3"
    assert not {"u1", "A0", "u2", "A1", "u3"} & {*_read(played)}

    await played.run("r4", "r3", "ALL u5", "A4")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u4 A3 u5 A4"


async def test_a_run_of_it_is_resumed_without_a_log_once_another_was_stored() -> None:
    played = await _begun(logs=False)
    await played.run("r2", None, "u3", "A2")
    await played.run("r3", "r2", "u4", "A3")

    await played.run("r4", "r2", "u5", "A4")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u5 A4"


async def test_a_run_before_it_is_resumed_without_a_log_as_it_ended() -> None:
    played = await _begun(logs=False)
    await played.run("r2", None, "u3", "A2")

    await played.run("r3", "r1", "u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u4 A3"


async def test_a_prompt_with_the_id_of_a_stored_answer_gets_one_of_its_own() -> None:
    played = await _begun()
    answer = next(m["id"] for m in await _row(played) if m.get("content") == "A1")

    await played.run("r2", None, answer, "A2")
    await played.run("r3", "r2", "ALL u4", "A3")

    assert played.told() == f"u1 A0 u2 A1 {answer} A2 u4 A3"
    ids = [message["id"] for message in await _row(played)]
    assert len(ids) == len({*ids})


async def test_a_whole_thread_posted_after_it_is_stored_as_posted() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")

    await played.run("r3", "r1", "ALL u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u4 A3"


async def test_a_whole_thread_posted_without_a_prompt_the_host_put_ahead_replaces_it() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")
    asked = {"id": "host", "role": "user", "content": "host", "metadata": {"m": "host"}}
    await played.host(lambda held: [asked, *held])
    await played.run("r3", "r2", "u4", "A3")
    assert played.told() == "host u1 A0 u2 A1 u3 A2 u4 A3"

    await played.run("r4", "r1", "ALL u5", "A4")

    assert played.told() == "u1 A0 u2 A1 u5 A4"


async def test_an_edit_of_the_first_prompt_still_replaces_the_thread() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")

    await played.run("r3", None, "u1*", "A3")

    assert played.told() == "u1* A3"


@pytest.mark.parametrize("posted", ["u2", "u2*"], ids=["again", "edited"])
async def test_a_later_stored_prompt_sent_alone_still_replaces_the_thread(posted: str) -> None:
    played = await _begun()

    await played.run("r2", None, posted, "A2")

    assert played.told() == f"{posted} A2"


async def test_a_whole_thread_posted_under_other_ids_is_not_stored_twice() -> None:
    played = await _begun()
    held = played._player._client["r1"]
    played._player._client["r1"] = [message | {"id": f"new-{message['id']}"} for message in held]

    await played.run("r2", "r1", "ALL u3", "A2")

    assert played.told() == "u1 A0 u2 A1 u3 A2"


async def test_an_older_prompt_edited_on_the_run_it_was_not_sent_to_is_refused() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")

    with pytest.raises(AssertionError, match="Message u2 is not named in the history"):
        await played.run("r3", "r2", "u2*", "A3")

    assert [m["content"] for m in await _row(played) if m["role"] == "user"] == ["u1", "u2", "u3"]


@pytest.mark.parametrize("script", ["send A1", "note ask", "note BREAK"])
async def test_the_steps_of_a_run_killed_before_it_stay_as_a_saved_run_stores_them(
    script: str,
) -> None:
    threads = []
    for kills in (True, False):
        played = _Played(kills=kills)
        await played.run("r0", None, "u1", "A0")
        await played.run("r1", "r0", "u2", f"{script} KILLED")
        await played.run("r2", None, "u3", "A2")
        threads.append([{k: v for k, v in m.items() if k != "id"} for m in played.thread])

    assert threads[0] == threads[1]
    assert len(threads[0]) > 6


async def test_so_do_those_that_only_a_snapshot_holds() -> None:
    played = await _begun(logs=False)
    await played.run("r2", "r1", "u3", "note A2 KILLED")

    await played.run("r3", None, "u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u3 r2-c1 =r2-c1 A2 u4 A3"
    assert _read(played) == ["u4"]


async def test_a_post_since_it_goes_on_where_its_run_was_resumed_after_another_branch() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")
    await played.run("r3", None, "u1*", "A3")
    assert played.told() == "u1* A3"
    await played.run("r4", "r2", "u4", "A4")
    assert played.told() == "u1 A0 u2 A1 u3 A2 u4 A4"

    await played.run("r5", "r4", "ALL u5", "A5")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u4 A4 u5 A5"


@pytest.mark.filterwarnings("ignore:Parts carrying the system voice")
async def test_a_message_the_client_sends_with_every_post_does_not_make_it_a_whole_thread() -> None:
    played = _Played()
    system = {"id": "sys", "role": "system", "content": "Be brief."}

    async def posts(run: str, *messages: dict[str, Any]) -> _Row:
        step = Step(run, None, "", [system, *messages], False, [f"to {run}"], killed=False)
        return (await played._player.run(step, kills=True))["thread"]

    await posts("r0", _posted("r0", "u1"))
    await posts("r1", second := _posted("r1", "u2"))
    answer = next(m for m in await _row(played) if m.get("content") == "to r1")
    thread = await posts("r2", second, answer, _posted("r2", "u3"))

    said = [message["content"] for message in thread]
    assert said == ["Be brief.", "u1", "to r0", "u2", "to r1", "u3", "to r2"]


async def test_a_post_that_holds_nothing_takes_no_turn_out() -> None:
    played = await _begun()

    with pytest.raises(AssertionError, match="refused 200 The run failed"):
        await played.run("r2", None, "", "A2")

    assert [m["content"] for m in await _row(played) if m["role"] == "user"] == ["u1", "u2"]


async def test_a_post_since_it_keeps_the_turns_after_a_run_that_no_browser_began() -> None:
    read: list[Any] = []
    server = _mount(read, id="helper")
    await _posts(server, [_prompt("u1")], "r1")
    second = _events(await _posts(server, [_prompt("u2")], "r2"))
    answer = next(e["messageId"] for e in second if e["type"] == "TEXT_MESSAGE_START")
    runner, user = AGUIHeadlessRunner(server), authenticated_user()
    await runner.run_to_first_stop("helper", "u3", user, timeout=60, thread_id="t1")

    held = [_prompt("u2"), {"id": answer, "role": "assistant", "content": "answer 2"}]
    await _posts(server, [*held, _prompt("u4")], "r4")

    assert await _said() == ["u1", "answer 1", "u2", "answer 2", "u4", "answer 4"]
    assert read[-1] == ["u2", "answer 2", "u4"]


def _unrecorded(held: _Row) -> _Row:
    return [message for message in held if message.get("activityType") != SAVED_RUN_ACTIVITY_TYPE]


async def test_it_is_added_to_a_thread_that_has_no_record() -> None:
    played = await _begun()
    await played.host(_unrecorded)

    await played.run("r2", None, "u3", "A2")
    await played.run("r3", "r2", "ALL u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u3 A2 u4 A3"


async def test_a_post_since_it_replaces_a_thread_that_lost_its_record() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")
    await played.host(_unrecorded)

    await played.run("r3", "r2", "ALL u4", "A3")

    assert played.told() == "u3 A2 u4 A3"


async def test_a_prompt_the_host_took_out_and_the_client_posts_again_can_be_edited() -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "A2")
    await played.host(_without("u3"))
    await played.run("r3", "r2", "ALL u4", "A3")
    assert played.told() == "u1 A0 u2 A1 u3 A2 u4 A3"

    await played.run("r4", "r3", "u3*", "A4")

    assert played.told() == "u1 A0 u2 A1 u3* A4"


async def test_a_prompt_that_resumes_a_run_is_no_start() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "note ask KILLED")
    await played.run("branch", "r0", "u9", "A9")
    await played.run("r2", "r1", "u3", "A2")
    kept = await _row(played)
    (record,) = (m for m in kept if m.get("activityType") == SAVED_RUN_ACTIVITY_TYPE)

    assert "starts" not in record["content"]


async def test_the_steps_of_a_killed_run_whose_turns_a_host_took_out_do_not_return() -> None:
    played = _Played(logs=False)
    await played.run("r0", None, "u1", "note ask KILLED")
    await played.host(lambda held: [m for m in held if m["role"] == "activity"])

    await played.run("r1", None, "u2", "A1")

    assert played.told() == "u2 A1"


@pytest.mark.parametrize("keep", [None, 1])
async def test_a_run_an_older_release_stored_reads_the_thread_from_its_first_turn(
    keep: int | None,
) -> None:
    played = await _begun(keep=keep)
    await saved_by_an_older_release()
    await played.run("r2", None, "u3", "A2")
    await played.host(_reworded("A0"))

    await played.run("r3", "r1", "u4", "A3")

    assert "A0" not in _read(played)
    assert played.told() == "u1 new u2 A1 u4 A3"


@pytest.mark.parametrize("keep", [None, 1])
async def test_so_it_reads_none_once_the_host_took_the_prompt_out(keep: int | None) -> None:
    played = await _begun(keep=keep)
    await played.run("r2", None, "u3", "note A2")
    await played.run("r3", "r2", "u4", "note note A3")
    await played.host(_without("u3", "u4", "A2"))

    await played.run("r4", "r3", "u5", "A4")

    assert not {"u1", "A0", "u2", "A1", "A2", "u3", "u4"} & {*_read(played)}


async def test_a_post_of_the_whole_thread_carries_on_no_change_of_the_host() -> None:
    played = await _begun()
    await played.host(_without("A0"))
    shown = [m for m in await _row(played) if m["role"] != "activity"]
    posted = [*shown, _posted("r2", "u3")]
    await played._player.run(Step("r2", None, "", posted, False, ["A2"], killed=False), kills=True)
    (record,) = (m for m in await _row(played) if m["role"] == "activity")

    assert record["content"]["run"] == "r2"
    assert "changed" not in record["content"]


async def test_the_turns_stay_where_the_project_keeps_no_steps_any_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    played = await _begun()
    await played.run("r2", None, "u3", "note A2 KILLED")
    monkeypatch.setattr(played._player._server._view, "_step_store", None)

    await played.run("r3", None, "u4", "A3")

    assert played.told() == "u1 A0 u2 A1 u3 r2-c1 =r2-c1 A2 u4 A3"
