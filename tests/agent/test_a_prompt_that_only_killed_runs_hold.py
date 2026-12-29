from __future__ import annotations

import pytest

from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize(
    ("keep", "runs", "posted"),
    [
        (1, [("u2", "note A1"), ("u3", "A2")], "u9 u2"),
        (4, [("u2", "note A1"), ("u3", "note A2"), ("u4", "note A3")], "u2"),
    ],
    ids=["beside-a-new-prompt", "alone"],
)
async def test_one_asked_again_drops_the_later_turns_even_where_the_model_reads_them(
    keep: int, runs: list[tuple[str, str]], posted: str
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    for at, (prompt, script) in enumerate(runs, 1):
        await played.run(f"r{at}", f"r{at - 1}", prompt, f"{script} KILLED")

    await played.run("r9", f"r{len(runs)}", posted, "Done")

    assert played.told() == f"u1 A0 {posted} Done"
