from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from itertools import count
from types import SimpleNamespace
from typing import Any

import pytest
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.models import StoredRunEvent

from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step

pytestmark = pytest.mark.django_db(transaction=True)

_OWNERS = count(10_000)
_IMAGE = {"type": "image", "source": {"type": "data", "value": "aGkK", "mimeType": "image/png"}}


def _posted(run: str, said: str) -> dict[str, Any]:
    """``u1`` as a prompt, with ``*`` an edit of it, with ``!`` a picture; ``r0-c1?`` answers it."""
    if said.endswith("?"):
        call = said.rstrip("?")
        return {"id": f"{run}-t", "role": "tool", "toolCallId": call, "content": "blue"}
    name = said.rstrip("*!")
    text = f"{name} edited" if "*" in said else name
    content = [{"type": "text", "text": text}, _IMAGE] if "!" in said else text
    return {"id": name, "role": "user", "content": content, "metadata": {"m": name}}


def _told(message: dict[str, Any]) -> str:
    """A prompt as it is posted, a call by its id, its result as ``=id`` and its note as ``+id``."""
    said = message.get("content")
    if message["role"] == "user":
        text = said if isinstance(said, str) else said[0]["text"]
        marks = "*" * text.endswith("edited") + "!" * (not isinstance(said, str))
        return f"{message['metadata']['m']}{marks}"
    if message["role"] == "tool":
        return f"={message['toolCallId']}"
    if message["role"] == "activity":
        return f"+{said['messages'][0]['content'].split()[-1]}"
    if message["role"] == "reasoning":
        return "thought"
    return " ".join([*(said or "").split(), *(c["id"] for c in message.get("toolCalls") or ())])


class _Played:
    """A thread whose runs are told in short, ``KILLED`` ones as such only where ``kills``."""

    def __init__(self, *, kills: bool = True, keep: int | None = None) -> None:
        owner = next(_OWNERS)
        self.user = SimpleNamespace(is_authenticated=True, pk=owner, username=f"u{owner}")
        self._player = _Player(Sequence("told", keep, []), self.user)
        self._kills = kills
        self.thread: list[dict[str, Any]] = []

    async def run(self, run: str, source: str | None, posted: str, script: str) -> None:
        step = Step(
            run_id=run,
            source=source,
            kind="",
            posted=[_posted(run, said) for said in posted.removeprefix("ALL ").split()],
            whole=posted.startswith("ALL "),
            script=script.removesuffix(" KILLED").split(),
            killed=script.endswith(" KILLED"),
        )
        outcome = await self._player.run(step, kills=self._kills)
        assert outcome["took"] == "ran"
        assert "passed" not in outcome
        self.thread = outcome.get("thread", self.thread)

    async def host(self, change: Callable[[list[dict[str, Any]]], list[dict[str, Any]]]) -> None:
        """Save the thread as a host's own code changes it."""
        request = AsyncRequestFactory().get("/")
        request.user = self.user
        store = self._player._worker.conversations
        held = await store.load("t1", request=request)
        await store.save(replace(held, messages=change([*held.messages])), request=request)

    def told(self) -> str:
        return " ".join(map(_told, self.thread))


async def _both(runs: list[tuple[str, str | None, str, str]], keep: int | None) -> list[_Played]:
    both = []
    for kills in (True, False):
        played = _Played(kills=kills, keep=keep)
        for run in runs:
            await played.run(*run)
        both.append(played)
    return both


_TURN = "u1 r0-c1 =r0-c1 +r0-c1"


@pytest.mark.parametrize(
    ("runs", "keep", "stored"),
    [
        pytest.param(
            [
                ("r0", None, "u1 u2", "send ask"),
                ("r1", "r0", "u2* r0-c2?", "send FAIL KILLED"),
                ("r2", "r1", "u3", "draw FAIL KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            None,
            "u1 u2* r0-c1 =r0-c1 +r0-c1 r0-c2 =r0-c2 r1-c1 =r1-c1 +r1-c1 u3 r2-c1 =r2-c1 u4 Done",
            id="an-edit-posted-ahead-of-an-answer",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "send draw FAIL"),
                ("r1", "r0", "u2", "draw FAIL"),
                ("r2", "r1", "u2*", "send FAIL KILLED"),
                ("r3", "r2", "u3", "Done"),
            ],
            None,
            f"{_TURN} r0-c2 =r0-c2 u2* r2-c1 =r2-c1 +r2-c1 u3 Done",
            id="a-note-that-the-saved-thread-had-lost",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "draw Done"),
                ("r1", "r0", "u2", "draw FAIL KILLED"),
                ("r2", "r1", "ALL u3", "A2 KILLED"),
                ("r3", "r0", "u4", "Done"),
            ],
            None,
            "u1 r0-c1 =r0-c1 Done u4 Done",
            id="a-whole-thread-with-empty-texts-posted-since",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "think send Done"),
                ("r1", "r0", "u2", "A1 KILLED"),
                ("r2", "r1", "ALL u3", "A2"),
                ("r3", "r0", "u4", "Done"),
            ],
            None,
            "u1 thought r0-c1 =r0-c1 +r0-c1 Done u4 Done",
            id="reasoning-that-a-client-does-not-post-back",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "draw ask KILLED"),
                ("r2", "r1", "u2* r1-c2?", "A2 KILLED"),
                ("r3", "r2", "u3", "Done"),
            ],
            None,
            "u1 A0 u2* r1-c1 =r1-c1 r1-c2 =r1-c2 A2 u3 Done",
            id="an-answer-posted-beside-an-edit",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2!", "draw FAIL KILLED"),
                ("r2", "r1", "u3! u4", "note A2 KILLED"),
                ("r3", "r2", "u5", "Done"),
            ],
            None,
            "u1 A0 u2! r1-c1 =r1-c1 u3! u4 r2-c1 =r2-c1 A2 u5 Done",
            id="prompts-with-files",
        ),
        *(
            pytest.param(
                [
                    ("r0", None, "u1", "A0"),
                    ("r1", "r0", "u2", "A1"),
                    ("r2", "r0", "u3", "draw A2 KILLED"),
                    ("r3", "r2", "u4", "Done"),
                ],
                keep,
                "u1 A0 u3 r2-c1 =r2-c1 A2 u4 Done",
                id=f"a-fork-from-an-older-run-{'compacted' if keep else 'whole'}",
            )
            for keep in (None, 1)
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "draw note A1 KILLED"),
                ("r2", "r1", "u3", "draw A2 KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            1,
            "u1 A0 u2 r1-c1 =r1-c1 r1-c2 =r1-c2 A1 u3 r2-c1 =r2-c1 A2 u4 Done",
            id="steps-that-a-compaction-took",
        ),
    ],
)
async def test_a_killed_run_is_stored_as_its_saved_twin(
    runs: list[tuple[str, str | None, str, str]], keep: int | None, stored: str
) -> None:
    killed, saved = await _both(runs, keep)

    assert killed.told() == stored
    assert killed.thread == saved.thread


def _without(*places: int) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    return lambda held: [message for at, message in enumerate(held) if at not in places]


def _reworded(at: int) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    return lambda held: [
        {**message, "content": "reworded"} if n == at else message for n, message in enumerate(held)
    ]


def _with_an_extra(at: int) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    extra = {"id": "extra", "role": "assistant", "content": "extra"}
    return lambda held: [*held[:at], extra, *held[at:]]


@pytest.mark.parametrize("keep", [None, 1])
@pytest.mark.parametrize(
    ("change", "stored"),
    [
        pytest.param(_reworded(1), "u1 reworded u2 r1-c1 =r1-c1 A1 u3 Done", id="reworded"),
        pytest.param(_without(1), "u1 u2 r1-c1 =r1-c1 A1 u3 Done", id="removed"),
        pytest.param(_with_an_extra(0), "extra u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done", id="put-first"),
        pytest.param(_with_an_extra(1), "u1 extra A0 u2 r1-c1 =r1-c1 A1 u3 Done", id="put-between"),
    ],
)
async def test_what_a_host_changed_in_the_thread_since_a_killed_run_stays(
    change: Any, stored: str, keep: int | None
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    # The record of the run that saved the thread stands ahead of its last message.
    await played.host(
        lambda held: (
            change([m for m in held if m.get("activityType") != SAVED_RUN_ACTIVITY_TYPE])
            + [m for m in held if m.get("activityType") == SAVED_RUN_ACTIVITY_TYPE]
        )
    )

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == stored


@pytest.mark.parametrize("keep", [None, 1])
async def test_a_last_message_that_a_host_changed_under_its_id_stays(keep: int | None) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "draw A0")
    await played.host(lambda held: [*held[:-1], {**held[-1], "content": "reworded"}])

    await played.run("r1", "r0", "u2", "Done")

    assert played.told() == "u1 r0-c1 =r0-c1 reworded u2 Done"


async def test_a_message_that_a_host_put_last_leaves_the_record_untrusted() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "draw A0")
    await played.host(_with_an_extra(9))

    await played.run("r1", "r0", "u2", "Done")

    assert played.told() == "u1 r0-c1 =r0-c1 A0 extra u2 Done"


async def test_a_record_in_the_logged_copy_of_an_older_release_is_not_stored() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    record = {"run": "r0", "last": "gone"}
    async for entry in StoredRunEvent.objects.filter(event__name="ag_ui.thread_before_run"):
        entry.event["value"]["messages"].insert(
            0,
            {
                "id": "saved-run-r0",
                "role": "activity",
                "activityType": SAVED_RUN_ACTIVITY_TYPE,
                "content": record,
            },
        )
        await entry.asave()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"
