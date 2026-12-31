from __future__ import annotations

from typing import Any

import pytest

from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _with_prompt(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [messages[0], {"id": "host", "role": "user", "content": "host"}, *messages[1:]]


def _without_prompt(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return messages[1:]


@pytest.mark.parametrize("change", [_with_prompt, _without_prompt], ids=["added", "deleted"])
@pytest.mark.parametrize("killed", ["", " KILLED"], ids=["saved", "killed"])
async def test_the_notes_of_the_runs_before_stay(change: Any, killed: str) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "send Done")
    await played.host(change)
    await played.run("r1", "r0", "u2", f"send FAIL{killed}")

    await played.run("r2", "r1", "ALL u3", "A2")

    first = "u1 r0-c1 =r0-c1 +r0-c1 Done"
    assert played.told() == f"{first} u2 r1-c1 =r1-c1 +r1-c1 u3 A2"


@pytest.mark.parametrize("change", [_with_prompt, _without_prompt], ids=["added", "deleted"])
@pytest.mark.parametrize("killed", ["", " KILLED"], ids=["saved", "killed"])
async def test_the_pictures_of_the_runs_before_stay(change: Any, killed: str) -> None:
    played = _Played()
    paints = Step("r0", None, kind="", posted=[], whole=False, script=["paint"], killed=False)
    played._player = _Player(Sequence("painted", None, [paints]), played.user)
    await played.run("r0", None, "u1", "paint A0")
    await played.host(change)
    await played.run("r1", "r0", "u2", f"paint A1{killed}")

    await played.run("r2", "r1", "ALL u3", "A2")

    roles = [message["role"] for message in played.thread]
    turn = ["user", "activity", "assistant"]
    assert roles == [*turn, *turn, "user", "assistant"]


@pytest.mark.parametrize("killed", ["", " KILLED"], ids=["saved", "killed"])
async def test_the_notes_stay_when_the_client_edits_a_prompt_the_host_deleted(killed: str) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.host(_without_prompt)
    await played.run("r1", "r0", "u1*", f"send A1{killed}")

    await played.run("r2", "r1", "ALL u3", "A2")

    assert played.told() == "u1* r1-c1 =r1-c1 +r1-c1 A1 u3 A2"


def _reworded_prompt(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [messages[0] | {"content": "host"}, *messages[1:]]


def _without_answer(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in messages if message.get("content") != "A0"]


@pytest.mark.parametrize(
    "change",
    [_with_prompt, _reworded_prompt, _without_answer],
    ids=["added", "reworded", "answer-deleted"],
)
async def test_it_replaces_the_thread_under_new_ids_too(change: Any) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    whole = [
        {"id": f"new-{n}", "role": "assistant" if text.startswith("A") else "user", "content": text}
        for n, text in enumerate(["u1", "A0", "u2", "A1", "u3"])
    ]
    await played.host(change)
    step = Step("r2", None, kind="", posted=whole, whole=False, script=["A2"], killed=False)

    left = await played._player.run(step, kills=False)

    assert [m["content"] for m in left["thread"]] == ["u1", "A0", "u2", "A1", "u3", "A2"]


@pytest.mark.parametrize(
    "texts",
    [["u1", "u2", "u3"], ["u1!", "A0!", "u2!", "A1!", "u3"], ["u8", "u9"]],
    ids=["prompts-alone", "every-text-differs", "two-new-prompts"],
)
async def test_so_does_every_post_but_one_new_prompt_where_it_shares_nothing(
    texts: list[str],
) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    posted = [
        {"id": f"new-{n}", "role": "assistant" if text.startswith("A") else "user", "content": text}
        for n, text in enumerate(texts)
    ]
    step = Step("r2", None, kind="", posted=posted, whole=False, script=["A2"], killed=False)

    left = await played._player.run(step, kills=False)

    assert [m["content"] for m in left["thread"]] == [*texts, "A2"]
