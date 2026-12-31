from __future__ import annotations

from typing import Any

import pytest
from django.test import AsyncRequestFactory

from tests.agent.is_start_save import is_start_save
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _dies_once_its_row_is_saved(monkeypatch: pytest.MonkeyPatch, played: _Played) -> None:
    """The worker dies as soon as the row of a run's start is stored: nothing later is kept."""
    worker = played._player._worker
    save, append = worker.conversations.save, worker.runs.append

    async def saved(conversation: Any, **options: Any) -> Any:
        stored = await save(conversation, **options)
        worker.gone = worker.gone or (worker.killed and is_start_save(conversation))
        return stored

    async def appended(run_id: str, events: Any, **options: Any) -> Any:
        return None if worker.gone else await append(run_id, events, **options)

    monkeypatch.setattr(worker.conversations, "save", saved)
    monkeypatch.setattr(worker.runs, "append", appended)


async def _has_a_step(played: _Played, run_id: str) -> bool:
    request = AsyncRequestFactory().get("/")
    request.user = played.user
    steps = played._player._worker.steps(request)
    return await steps.latest_snapshot(run_id=run_id) is not None


@pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])
async def test_it_stores_the_new_prompt_in_the_row_and_the_first_step_to_resume_it_from(
    monkeypatch: pytest.MonkeyPatch, logs: bool
) -> None:
    played = _Played(logs=logs)
    _dies_once_its_row_is_saved(monkeypatch, played)
    await played.run("r0", None, "u1", "A0")

    await played.run("r1", "r0", "u2", "note A1 KILLED")

    row = (await played._player._stored())["thread"]
    assert [m["content"] for m in row] == ["u1", "A0", "u2"]
    assert await _has_a_step(played, "r1")
    await played.run("r2", "r1", "u3", "Done")
    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 u3 Done"
