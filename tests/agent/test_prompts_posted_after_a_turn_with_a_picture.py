from __future__ import annotations

from typing import Any

import pytest
from django.test import AsyncRequestFactory
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai_harness.compaction import SummarizingCompaction

from tests.agent.replay import play
from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _painting(*, keep: int | None = None, logs: bool = True) -> _Played:
    played = _Played()
    paints = Step("r0", None, kind="", posted=[], whole=False, script=["paint"], killed=False)
    played._player = _Player(Sequence("painted", keep, [paints], logs), played.user)
    return played


def _said(played: _Played) -> list[str]:
    return [
        "picture" if message["role"] == "activity" else str(message.get("content"))
        for message in played.thread
    ]


async def test_the_answer_stays_when_its_prompt_is_posted_again_beside_a_new_one() -> None:
    played = _painting()
    await played.run("r0", None, "u1", "paint A0")
    await played.run("r1", "r0", "u1 u3", "A1")
    await played.run("r2", "r0", "u5", "A2")

    await played.run("r3", "r1", "u4", "A3")

    kept = ["u1", "picture", "A0"]
    assert _said(played) == [*kept, "u3", "A1", "u4", "A3"]


async def test_the_model_reads_an_edit_posted_beside_a_new_prompt() -> None:
    played = _painting()
    await played.run("r0", None, "u1 u2", "paint A0")

    await played.run("r1", "r0", "u2* u3", "A1")

    assert "u2 edited" in str(played._player._read[-1])


_FILE = {"media_type": "image/png", "url": "data:image/png;base64,aGk="}


@pytest.mark.parametrize(
    ("kind", "content"), [("pydantic_ai_file", _FILE), ("report", {"title": "Report"})]
)
async def test_what_followed_a_prompt_goes_with_it_when_the_client_posts_the_thread_without_it(
    kind: str, content: dict[str, Any]
) -> None:
    played = _painting()
    await played.run("r0", None, "u1", "A0")
    shown = {"id": "shown", "role": "activity", "activityType": kind, "content": content}
    asked = {"id": "host", "role": "user", "content": "host"}
    await played.run("r1", "r0", "u2", "A1")
    await played.host(lambda messages: [*messages[:2], asked, shown, *messages[2:]])

    await played.run("r2", "r1", "ALL u3", "A2")

    read = str(played._player._read[-1])
    assert "file" not in read and "Report" not in read
    assert _said(played) == ["u1", "A0", "u2", "A1", "u3", "A2"]


@pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])
async def test_a_compacted_prompt_posted_beside_a_new_one_is_not_refused(
    monkeypatch: pytest.MonkeyPatch, logs: bool
) -> None:
    def summarizing(keep_messages: int) -> SummarizingCompaction[Any]:
        summary = FunctionModel(lambda _m, _i: ModelResponse(parts=[TextPart("SUMMARY")]))
        return SummarizingCompaction(model=summary, keep_messages=keep_messages)

    monkeypatch.setattr(play, "SlidingWindowCompaction", summarizing)
    played = _painting(keep=2, logs=logs)
    await played.run("r0", None, "u1", "paint A0")
    for at in (1, 2, 3):
        await played.run(f"r{at}", f"r{at - 1}", f"u{at + 1}", f"A{at}")
    assert "SUMMARY" in str(played._player._read[-1])

    await played.run("r4", "r3", "u1 u5", "A4")

    turns = ["u2", "A1", "u3", "A2", "u4", "A3", "u5", "A4"]
    assert _said(played) == ["u1", "picture", "A0", *turns]
    request = AsyncRequestFactory().get("/")
    request.user = played.user
    held = await played._player._worker.runs.get("t1", request=request)
    assert (held and held.last_run_id) == ("r4" if logs else None)


async def test_the_picture_stays_when_the_client_posts_the_thread_without_its_greeting() -> None:
    played = _painting()
    await played.run("r0", None, "u1", "paint A0")
    welcome = {"id": "welcome", "role": "assistant", "content": "welcome"}
    await played.host(lambda messages: [welcome, *messages])

    await played.run("r1", "r0", "ALL u2", "A1")

    assert _said(played) == ["u1", "picture", "A0", "u2", "A1"]


async def test_the_picture_stays_when_the_whole_thread_is_posted_to_the_resume_route() -> None:
    played = _painting()

    async def whole(run: str, source: str, prompt: str) -> None:
        shown = ("user", "assistant", "tool")
        held = [m for m in played._player._client[source] if m["role"] in shown]
        asked = {"id": prompt, "role": "user", "content": prompt}
        posted = [*held, asked]
        step = Step(run, source, kind="", posted=posted, whole=False, script=["A"], killed=False)
        played.thread = (await played._player.run(step, kills=False))["thread"]

    await played.run("r0", None, "u1", "paint A0")
    await whole("r1", "r0", "u3")
    await whole("r2", "r0", "u5")

    await whole("r3", "r1", "u4")

    assert _said(played) == ["u1", "picture", "A0", "u3", "A", "u4", "A"]


async def test_no_result_is_stored_without_its_call() -> None:
    played = _painting()
    await played.run("r0", None, "u1", "paint ask")
    await played.run("r1", "r0", "u1 r0-c1? u3", "A1")
    await played.run("r2", None, "u5", "A2")

    await played.run("r3", "r1", "u4", "A3")

    calls = [call["id"] for m in played.thread for call in m.get("toolCalls") or ()]
    assert calls == [m["toolCallId"] for m in played.thread if m["role"] == "tool"] == ["r0-c1"]
