from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from django.test import AsyncRequestFactory

import django_ag_ui.agent.run_owner as run_owner_module
from tests.agent.replay.play import _Player
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _cancels(monkeypatch: pytest.MonkeyPatch) -> None:
    """At ``CANCEL`` the answer says ``dr``, and the person cancels the run before the rest."""
    monkeypatch.setattr(run_owner_module, "_WATCH_SECONDS", 0.01)
    real = _Player._stream

    async def stream(self: _Player, messages: list[Any], info: Any) -> AsyncIterator[Any]:
        if self._script[0] != "CANCEL":
            async for delta in real(self, messages, info):
                yield delta
            return
        self._script.pop(0)
        self._read.append([])
        yield "dr"
        request = AsyncRequestFactory().post("/agent/threads/t1/cancel/")
        request.user = self._user
        response = await self._view("thread_cancel")(request, thread_id="t1")
        assert response.status_code == 202
        await asyncio.Event().wait()

    monkeypatch.setattr(_Player, "_stream", stream)


@pytest.mark.parametrize("keep", [None, 1])
@pytest.mark.parametrize(
    ("script", "stored"),
    [("CANCEL", "dr"), ("draw CANCEL", "r1-c1 =r1-c1 dr")],
    ids=["no-step-before-it", "after-a-tool-call"],
)
async def test_what_it_had_said_is_still_stored_after_the_next_message(
    script: str, stored: str, keep: int | None
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", script)
    assert played.told() == f"u1 A0 u2 {stored}"

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == f"u1 A0 u2 {stored} u3 Done"
