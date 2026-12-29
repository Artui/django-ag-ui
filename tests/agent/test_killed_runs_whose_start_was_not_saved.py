from __future__ import annotations

import pytest

from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played
from tests.agent.without_thread_copies import without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [None, 1, 2])
@pytest.mark.parametrize("logs", ["copied", "no-copy", "an-older-release"])
@pytest.mark.parametrize(
    ("second", "third"),
    [("u2", "u3"), ("u2@", "u3"), ("u2", "u3@"), ("u2 u5", "u3")],
    ids=["prompts", "a-picture", "a-picture-last", "two-prompts"],
)
async def test_each_killed_run_keeps_its_turn_where_no_start_was_saved(
    second: str, third: str, logs: str, keep: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fails(self: AgentSession) -> None:
        raise RuntimeError("the store is down")

    def refused(messages: object) -> dict[str, object]:
        raise RuntimeError("no copy")

    monkeypatch.setattr(AgentSession, "_store_start", fails)
    if logs == "no-copy":
        monkeypatch.setattr(ThreadBeforeRun, "entry", refused)
    if logs == "an-older-release":
        without_thread_copies(monkeypatch)
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", second, "note A1 KILLED")
    await played.run("r2", "r1", third, "A2 KILLED")
    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == f"u1 A0 {second} r1-c1 =r1-c1 A1 {third} A2 u4 Done"
