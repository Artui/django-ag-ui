from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredSnapshot

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize(
    ("keep", "runs", "posted", "stored"),
    [
        (1, [("u2", "note A1"), ("u3", "A2")], "u9 u2", "u3 A2 u9 u2"),
        (
            4,
            [("u2", "note A1"), ("u3", "note A2"), ("u4", "note A3")],
            "u2",
            "u4 r3-c1 =r3-c1 A3 u2",
        ),
    ],
    ids=["beside-a-new-prompt", "alone"],
)
async def test_one_asked_again_comes_after_the_later_turns_that_the_model_reads(
    keep: int, runs: list[tuple[str, str]], posted: str, stored: str
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    for at, (prompt, script) in enumerate(runs, 1):
        await played.run(f"r{at}", f"r{at - 1}", prompt, f"{script} KILLED")

    await played.run("r9", f"r{len(runs)}", posted, "Done")

    assert played.told() == f"u1 A0 {stored} Done"


async def test_a_picture_that_no_killed_run_holds_is_not_looked_for_in_the_saved_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    played = _Played(keep=2)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2!", "A1 KILLED")
    await played.run("r2", "r1", "u3", "note note A2 KILLED")
    await StoredSnapshot.objects.filter(run_id="r1").aupdate(messages=[])
    reads = []
    held = DefaultStepStore.latest_snapshot

    async def counted(self: Any, *, run_id: str, **options: Any) -> Any:
        reads.append(run_id)
        return await held(self, run_id=run_id, **options)

    monkeypatch.setattr(DefaultStepStore, "latest_snapshot", counted)
    await played.run("r3", "r2", "u4", "Done")

    assert reads == ["r2", "r1"]
