from __future__ import annotations

import json

import pytest
from ag_ui.core import RunAgentInput, UserMessage
from django.test import AsyncRequestFactory

import tests.agent.replay.play as play_module
from tests.agent.logs_no_copy import logs_no_copy
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played, _saves_no_start

pytestmark = pytest.mark.django_db(transaction=True)


async def _killed_under(played: _Played, parent_run_id: str) -> None:
    """A run with no client, on thread ``t2``, naming a parent; its worker dies before its end."""
    player = played._player
    player._script, player._run_id, player._called = ["note", "A2"], "r2", 0
    request = AsyncRequestFactory().post("/agent/")
    request.user = played.user
    run_input = RunAgentInput(
        thread_id="t2",
        run_id="r2",
        state={},
        messages=[UserMessage(id="u3", content="u3", metadata={"m": "u3"})],
        tools=[],
        context=[],
        forwarded_props={},
    )
    player._worker.killed = True
    owner = await player._server.start_headless(
        request, run_input, timeout=30, parent_run_id=parent_run_id
    )
    await owner.wait()
    player._worker.killed = player._worker.gone = False
    player._sent.add("u3")
    player._client["r2"] = [json.loads(run_input.messages[0].model_dump_json(by_alias=True))]
    player._stands["r2"], player._before["r2"] = "r2", None


async def test_a_resume_does_not_take_up_the_turns_before_the_parent_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", None, "u2", "note A1 KILLED")
    monkeypatch.setattr(play_module, "_THREAD", "t2")
    with monkeypatch.context() as leaves_only_a_log:
        logs_no_copy(leaves_only_a_log)
        _saves_no_start(leaves_only_a_log)
        await _killed_under(played, "r1")

    await played.run("r3", "r2", "u4", "Done")

    told = played.told().split()
    assert {"u1", "A0"}.isdisjoint(told)
    assert told[-6:] == ["u3", "r2-c1", "=r2-c1", "A2", "u4", "Done"]
