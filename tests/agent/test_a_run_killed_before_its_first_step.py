from __future__ import annotations

from typing import Any

import pytest

from tests.agent.is_start_save import is_start_save
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _reworded(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**m, "content": "u2 edited"} if m["id"] == "u2" else m for m in messages]


@pytest.mark.parametrize("keep", [None, 2])
async def test_the_run_before_keeps_what_a_host_changed(keep: int | None) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.host(_reworded)
    await played.run("r2", "r1", "u3", "ask KILLED")

    await played.run("r3", "r1", "u4", "Done")

    assert played.told() == "u1 A0 u2* A1 u4 Done"


@pytest.mark.parametrize("keep", [None, 2])
async def test_with_no_run_store_the_call_it_asked_can_be_answered(keep: int | None) -> None:
    played = _Played(keep=keep, logs=False)
    await played.run("r0", None, "u1", "note note A0")
    await played.run("r1", "r0", "u2", "note ask")
    await played.host(_reworded)
    await played.run("r2", "r1", "r1-c2? u3", "ask KILLED")

    await played.run("r3", "r2", "u4 r2-c1?", "Done")

    calls = "r0-c1 =r0-c1 r0-c2 =r0-c2"
    answered = "r1-c1 =r1-c1 r1-c2 =r1-c2"
    assert played.told() == f"u1 {calls} A0 u2* {answered} u3 r2-c1 u4 =r2-c1 Done"


async def test_the_thread_is_saved_at_the_first_step_and_at_the_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    played = _Played()
    store = played._player._worker.conversations
    saves: list[tuple[bool, list[str]]] = []
    save = store.save

    async def seen(conversation: Any, **options: Any) -> Any:
        shown = [m["role"] for m in conversation.messages if m["role"] != "activity"]
        saves.append((is_start_save(conversation), shown))
        return await save(conversation, **options)

    monkeypatch.setattr(store, "save", seen)

    await played.run("r0", None, "u1", "draw draw A0")

    calls = ["assistant", "tool"] * 2
    assert saves == [(True, ["user"]), (False, ["user", *calls, "assistant"])]
