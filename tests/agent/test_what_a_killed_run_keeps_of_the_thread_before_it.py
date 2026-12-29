from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.models import StoredRunEvent

from tests.agent.test_a_killed_run_is_read_from_its_log import _of_a_host, _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _rated(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**m, "metadata": {**(m.get("metadata") or {}), "rated": 5}} for m in held]


async def test_the_metadata_that_a_host_gave_an_answer_stays() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.host(_of_a_host(_rated))
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    await played.run("r2", "r1", "u3", "Done")

    [answer] = [message for message in played.thread if message.get("content") == "A0"]
    assert answer["metadata"]["rated"] == 5


async def test_a_message_of_a_subagent_in_the_logged_copy_is_not_stored_after_a_compaction() -> (
    None
):
    played = _Played(keep=1)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    said = {"id": "s", "role": "assistant", "content": "of a subagent", "subagentRunId": "s1"}
    copy = await StoredRunEvent.objects.aget(
        event__name="ag_ui.thread_before_run", log__run_id="r1"
    )
    copy.event["value"]["messages"][-1:-1] = [said]
    await copy.asave()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"


async def test_an_activity_that_a_host_took_out_since_does_not_come_back() -> None:
    activity = {"id": "x", "role": "activity", "activityType": "plan", "content": {}}
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.host(_of_a_host(lambda held: [*held[:1], activity, *held[1:]]))
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    await played.host(_of_a_host(lambda held: [m for m in held if m["id"] != "x"]))

    await played.run("r2", "r1", "u3", "Done")

    assert "plan" not in [message.get("activityType") for message in played.thread]


async def test_the_metadata_that_a_host_gave_a_prompt_sent_again_stays() -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u1", "draw A1 KILLED")
    await played.host(_of_a_host(_rated))
    await played.run("r2", "r1", "u2", "Done")

    assert played.told() == "u1 r1-c1 =r1-c1 A1 u2 Done"
    assert played.thread[0]["metadata"] == {"m": "u1", "rated": 5}


_PROMPT = {"id": "xu", "role": "user", "content": "xu", "metadata": {"m": "xu"}}


def _with_empty_texts(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**m, "content": ""} if m.get("toolCalls") else m for m in held]


@pytest.mark.parametrize(
    ("change", "runs", "stored"),
    [
        pytest.param(
            lambda held: [*held[:1], _PROMPT, *held[1:]],
            [("r1", "u1", "draw A1 KILLED")],
            "u0! u1 r1-c1 =r1-c1 A1 u9 Done",
            id="a-prompt-ahead-of-one-sent-again",
        ),
        pytest.param(
            lambda held: [*held[:1], _PROMPT, *held[1:]],
            [("r1", "u1*", "draw A1 KILLED"), ("r2", "u2", "note A2 KILLED")],
            "u0! u1* r1-c1 =r1-c1 A1 u2 r2-c1 =r2-c1 A2 u9 Done",
            id="a-prompt-ahead-of-an-edited-one",
        ),
        pytest.param(
            _with_empty_texts,
            [("r1", "u2", "draw A1 KILLED")],
            "u0! u1 r0-c1 =r0-c1 +r0-c1 r0-c2 =r0-c2 A0 u2 r1-c1 =r1-c1 A1 u9 Done",
            id="an-empty-text-for-a-call",
        ),
    ],
)
async def test_what_a_host_changed_ahead_of_a_killed_run_is_as_its_saved_twin_has_it(
    change: Any, runs: list[tuple[str, str, str]], stored: str
) -> None:
    both = []
    for kills in (True, False):
        played = _Played(kills=kills, keep=1)
        await played.run("r0", None, "u0! u1", "send draw A0")
        await played.host(_of_a_host(change))
        source = "r0"
        for run, posted, script in runs:
            await played.run(run, source, posted, script)
            source = run
        await played.run("r9", source, "u9", "Done")
        both.append(played)

    killed, saved = both
    assert killed.told() == stored
    assert killed.thread == saved.thread


async def test_the_text_that_a_host_gave_a_call_stays_after_a_compaction() -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u1", "draw A0")
    await played.run("r1", "r0", "u2", "A1 KILLED")
    await played.host(
        _of_a_host(lambda held: [{**m, "content": "why"} if "toolCalls" in m else m for m in held])
    )
    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 why r0-c1 =r0-c1 A0 u2 A1 u3 Done"


async def test_a_prompt_that_a_host_added_since_two_killed_runs_stays() -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u0! u1", "draw A0")
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    await played.run("r2", "r1", "u3", "note A2 KILLED")
    await played.host(_of_a_host(lambda held: [*held[:1], _PROMPT, *held[1:]]))
    await played.run("r3", "r2", "u4", "Done")

    turns = "r0-c1 =r0-c1 A0 u2 r1-c1 =r1-c1 A1 u3 r2-c1 =r2-c1 A2 u4 Done"
    assert played.told() == f"u0! xu u1 {turns}"
