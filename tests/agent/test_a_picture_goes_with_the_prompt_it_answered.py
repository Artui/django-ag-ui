from __future__ import annotations

import pytest

from django_ag_ui.agent.agent_session import AgentSession
from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _painted(*, logs: bool) -> _Played:
    played = _Played()
    paints = Step("r0", None, kind="", posted=[], whole=False, script=["paint"], killed=False)
    played._player = _Player(Sequence("painted", None, [paints], logs), played.user)
    return played


@pytest.mark.parametrize("logs", [True, False])
@pytest.mark.parametrize("killed", ["", " KILLED"])
async def test_an_edit_of_the_first_prompt_beside_a_new_one_drops_its_picture(
    killed: str, logs: bool
) -> None:
    played = _painted(logs=logs)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u1*", f"paint A1{killed}")
    assert killed or [m["activityType"] for m in played.thread[1:-1]] == ["pydantic_ai_file"]

    await played.run("r2", "r1", "u1 u2", "A2")

    assert [message["role"] for message in played.thread] == ["user", "user", "assistant"]
    assert played.told() == "u1 u2 A2"


async def test_a_picture_of_a_killed_run_stays_where_no_start_was_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def none(self: AgentSession) -> None:
        return None

    monkeypatch.setattr(AgentSession, "_store_start", none)
    played = _painted(logs=True)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "paint A1 KILLED")
    await played.run("r2", "r1", "u3", "A2 KILLED")

    await played.run("r3", "r2", "u4", "A3")

    said = [m.get("activityType", m["role"]) for m in played.thread]
    turn = ["user", "assistant"]
    assert said == [*turn, "user", "pydantic_ai_file", "assistant", *turn, *turn]
