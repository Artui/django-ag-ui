from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.models import StoredRunEvent
from pydantic_ai.models.function import DeltaToolCall

from tests.agent.replay.play import _Player
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _wordier(monkeypatch: pytest.MonkeyPatch) -> None:
    """``dr...`` says ``dr`` before the provider fails, and ``Let+draw`` calls as it speaks."""
    real = _Player._stream

    async def stream(self: _Player, messages: list[Any], info: Any) -> AsyncIterator[Any]:
        said, broke, _ = self._script[0].partition("...")
        text, _, tool = said.partition("+")
        if not broke and not tool:
            async for delta in real(self, messages, info):
                yield delta
            return
        self._script.pop(0)
        self._read.append([])
        yield text
        if broke:
            self._worker.gone = self._worker.killed and self._called > 0
            raise RuntimeError("the provider is down")
        self._called += 1
        name = f"{self._run_id}-c{self._called}"
        yield {1: DeltaToolCall(name=tool, json_args="{}", tool_call_id=name)}

    monkeypatch.setattr(_Player, "_stream", stream)


async def _row(played: _Played) -> list[Any]:
    request = AsyncRequestFactory().get("/")
    request.user = played.user
    held = await played._player._worker.conversations.load("t1", request=request)
    return [message for message in held.messages if message["role"] != "activity"]


@pytest.mark.parametrize("keep", [None, 1])
@pytest.mark.parametrize(
    ("script", "stored"),
    [("dr... KILLED", "dr"), ("draw dr... KILLED", "r1-c1 =r1-c1 dr")],
    ids=["no-step-before-it", "the-result-before-it-reads-on"],
)
async def test_what_an_answer_said_before_it_broke_off_is_stored_after_the_steps(
    script: str, stored: str, keep: int | None
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", script)
    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == f"u1 A0 u2 {stored} u3 Done"


@pytest.mark.parametrize("keep", [None, 1])
async def test_the_model_does_not_read_a_first_answer_that_broke_off_though_the_thread_keeps_it(
    keep: int | None,
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "dr... KILLED")
    await played.run("r2", "r1", "u3", "Done")

    read = played._player._read[-1]
    assert ["user-prompt", "u2"] in read
    assert ["text", "dr"] not in read
    assert played.told() == "u1 A0 u2 dr u3 Done"


async def test_an_answer_whose_end_never_reached_the_log_keeps_the_id_it_was_streamed_under() -> (
    None
):
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw Answer KILLED")
    events = StoredRunEvent.objects.filter(log__run_id="r1", event__type="TEXT_MESSAGE_CONTENT")
    said = await events.aget()
    said.event["delta"] = "Ans"
    await said.asave()

    await played.run("r2", "r1", "u3", "Done")

    row = await _row(played)
    [answer] = [message for message in row if message.get("content") == "Answer"]
    assert answer["id"] == said.event["messageId"]
    assert len({message["id"] for message in row}) == len(row)


@pytest.mark.parametrize("keep", [1, 2])
async def test_a_call_whose_later_answer_starts_as_its_own_text_does_stays(
    keep: int,
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "Let+draw Letter KILLED")
    called = await StoredRunEvent.objects.aget(log__run_id="r1", event__type="TOOL_CALL_END")
    await StoredRunEvent.objects.filter(log__run_id="r1", pk__gt=called.pk).adelete()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 A0 u2 Let r1-c1 =r1-c1 Letter u3 Done"
