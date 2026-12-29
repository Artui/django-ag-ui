from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from itertools import count
from types import SimpleNamespace
from typing import Any

import pytest
from django.test import AsyncRequestFactory
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRunEvent

from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step

pytestmark = pytest.mark.django_db(transaction=True)

_OWNERS = count(10_000)
_IMAGE = {"type": "image", "source": {"type": "data", "value": "aGkK", "mimeType": "image/png"}}
_LINK = {"type": "image", "source": {"type": "url", "value": "https://e.x/a.png"}}


def _posted(run: str, said: str) -> dict[str, Any]:
    """``u1``, ``*`` edited, a picture as ``!`` or link ``@``, alone ``#`` or ``~``; ``c?``."""
    if said.endswith("?"):
        call = said.rstrip("?")
        return {"id": f"{run}-t", "role": "tool", "toolCallId": call, "content": "blue"}
    name = said.rstrip("*!@#~")
    text = f"{name} edited" if "*" in said else name
    files = [_IMAGE] * ("!" in said or "#" in said) + [_LINK] * ("@" in said or "~" in said)
    content = [*([] if "#" in said or "~" in said else [{"type": "text", "text": text}]), *files]
    content = content if files else text
    return {"id": name, "role": "user", "content": content, "metadata": {"m": name}}


def _told(message: dict[str, Any]) -> str:
    """A prompt as it is posted, a call by its id, its result as ``=id`` and its note as ``+id``."""
    said = message.get("content")
    if message["role"] == "user":
        parts = [{"type": "text", "text": said}] if isinstance(said, str) else said
        text = "".join(part["text"] for part in parts if part["type"] == "text")
        links = [part["source"]["type"] for part in parts if "source" in part]
        shown = "".join(
            ("@" if text else "~") if n == "url" else "!" if text else "#" for n in links
        )
        marks = "*" * text.endswith("edited") + shown
        return f"{(message.get('metadata') or {}).get('m', 'nameless')}{marks}"
    if message["role"] == "tool":
        return f"={message['toolCallId']}"
    if message["role"] == "activity":
        return f"+{said['messages'][0]['content'].split()[-1]}"
    if message["role"] == "reasoning":
        return "thought"
    return " ".join([*(said or "").split(), *(c["id"] for c in message.get("toolCalls") or ())])


class _Played:
    """A thread whose runs are told in short, ``KILLED`` ones as such only where ``kills``."""

    def __init__(self, *, kills: bool = True, keep: int | None = None, logs: bool = True) -> None:
        owner = next(_OWNERS)
        self.user = SimpleNamespace(is_authenticated=True, pk=owner, username=f"u{owner}")
        self._player = _Player(Sequence("told", keep, []), self.user, logs=logs)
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
_STARTED = pytest.mark.parametrize("started", [True, False], ids=["start-saved", "no-start-saved"])


def _saves_no_start(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(self: AgentSession) -> None:
        return None

    monkeypatch.setattr(AgentSession, "_store_start", none)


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
        *(
            pytest.param(
                [
                    ("r0", None, "u1", "A0"),
                    ("r1", "r0", "u2", "draw FAIL KILLED"),
                    ("r2", "r1", "u3", "ask"),
                    ("r3", "r1", "u4", "note Done KILLED"),
                    ("r4", "r3", "u5", "Done"),
                ],
                keep,
                "u1 A0 u2 r1-c1 =r1-c1 u4 r3-c1 =r3-c1 Done u5 Done",
                id=f"a-fork-from-a-killed-run-{'compacted' if keep else 'whole'}",
            )
            for keep in (None, 1)
        ),
        pytest.param(
            [
                ("r0", None, "u1! u2!", "send draw ask"),
                ("r1", "r0", "u2* r0-c3?", "send FAIL KILLED"),
                ("r2", "r1", "u4 u5", "draw FAIL KILLED"),
                ("r3", "r2", "u5 u6", "Done"),
            ],
            None,
            "u1! u2* r0-c1 =r0-c1 +r0-c1 r0-c2 =r0-c2 r0-c3 =r0-c3 r1-c1 =r1-c1 +r1-c1 u4 u5"
            " r2-c1 =r2-c1 u6 Done",
            id="a-prompt-posted-again-after-an-edit-ahead-of-an-answer",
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
        pytest.param(
            [
                ("r0", None, "u1 u2!", "send ask"),
                ("r1", "r0", "u2* r0-c2?", "send FAIL KILLED"),
                ("r2", "r1", "u3", "draw FAIL KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            None,
            "u1 u2* r0-c1 =r0-c1 +r0-c1 r0-c2 =r0-c2 r1-c1 =r1-c1 +r1-c1 u3 r2-c1 =r2-c1 u4 Done",
            id="a-picture-edited-to-text-ahead-of-an-answer",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "send ask"),
                ("r1", "r0", "r0-c2? u2", "send note FAIL KILLED"),
                ("r2", "r1", "u1", "think A2 KILLED"),
                ("r3", "r2", "u1 u4", "note A3 KILLED"),
                ("r4", "r0", "r0-c2? u1 u5", "send A4"),
            ],
            None,
            f"{_TURN} r0-c2 =r0-c2 u5 r4-c1 =r4-c1 +r4-c1 A4",
            id="a-call-that-a-killed-run-had-answered-before",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "draw note ask"),
                ("r1", "r0", "r0-c3?", "A1"),
                ("r2", "r1", "u1*", "send A2 KILLED"),
                ("r3", "r2", "ALL u5", "send A3 KILLED"),
                ("r4", "r3", "u6", "Done KILLED"),
                ("r5", "r4", "u6* u8", "Done"),
            ],
            None,
            "u1* r2-c1 =r2-c1 +r2-c1 A2 u5 r3-c1 =r3-c1 +r3-c1 A3 u6* u8 Done",
            id="a-note-that-a-whole-thread-posted-since-left-out",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "A1"),
                ("r2", "r1", "u2@", "note note A2 KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            2,
            "u1 A0 u2@ r2-c1 =r2-c1 r2-c2 =r2-c2 A2 u4 Done",
            id="a-linked-picture-added-to-a-prompt",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "A1"),
                ("r2", "r1", "u2@ u3", "note note A2 KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            1,
            "u1 A0 u2@ u3 r2-c1 =r2-c1 r2-c2 =r2-c2 A2 u4 Done",
            id="a-linked-picture-added-ahead-of-a-new-prompt",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "A1"),
                ("r2", "r1", "u2!", "note FAIL KILLED"),
                ("r3", "r2", "u2!", "send note A3 KILLED"),
                ("r4", "r3", "u4", "Done"),
            ],
            1,
            "u1 A0 u2! r3-c1 =r3-c1 +r3-c1 r3-c2 =r3-c2 A3 u4 Done",
            id="a-picture-added-to-a-prompt-that-two-killed-runs-were-sent",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2#", "note FAIL KILLED"),
                ("r2", "r1", "u2#", "send note A2 KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            2,
            "u1 A0 u2# r2-c1 =r2-c1 +r2-c1 r2-c2 =r2-c2 A2 u4 Done",
            id="a-picture-that-only-the-run-before-still-holds",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2!", "note FAIL KILLED"),
                ("r2", "r1", "u3", "note note A2 KILLED"),
                ("r3", "r2", "u4", "note note A3 KILLED"),
                ("r4", "r3", "u5", "Done"),
            ],
            2,
            "u1 A0 u2! r1-c1 =r1-c1 u3 r2-c1 =r2-c1 r2-c2 =r2-c2 A2"
            " u4 r3-c1 =r3-c1 r3-c2 =r3-c2 A3 u5 Done",
            id="a-picture-that-only-a-run-further-back-still-holds",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "A1"),
                ("r2", "r0", "u2@", "note note A2"),
                ("r3", "r1", "u3", "A3"),
                ("r4", "r2", "u4", "Done"),
            ],
            1,
            "u1 A0 u2@ r2-c1 =r2-c1 r2-c2 =r2-c2 A2 u4 Done",
            id="a-linked-picture-added-to-a-run-from-before-another",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2!", "note note A1"),
                ("r2", "r0", "u2@", "A2"),
                ("r3", "r1", "u4", "Done"),
            ],
            1,
            "u1 A0 u2 r1-c1 =r1-c1 r1-c2 =r1-c2 A1 u4 Done",
            id="another-branch-has-a-picture-for-one-in-no-store",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2", "send ask KILLED"),
                ("r2", "r1", "u2! r1-c2?", "A2 KILLED"),
                ("r3", "r2", "u3", "Done"),
            ],
            None,
            "u1 A0 u2! r1-c1 =r1-c1 +r1-c1 r1-c2 =r1-c2 A2 u3 Done",
            id="a-picture-added-ahead-of-an-answer",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2!", "send ask KILLED"),
                ("r2", "r1", "u2@ r1-c2?", "A2 KILLED"),
                ("r3", "r2", "u3", "Done"),
            ],
            None,
            "u1 A0 u2@ r1-c1 =r1-c1 +r1-c1 r1-c2 =r1-c2 A2 u3 Done",
            id="a-picture-replaced-ahead-of-an-answer",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2!", "send ask"),
                ("r2", "r1", "u3 r1-c2?", "A2 KILLED"),
                ("r3", "r1", "u2@ r1-c2?", "Done"),
            ],
            None,
            "u1 A0 u2@ r1-c1 =r1-c1 +r1-c1 r1-c2 =r1-c2 Done",
            id="a-picture-replaced-ahead-of-an-answer-given-twice",
        ),
        pytest.param(
            [
                ("r0", None, "u1", "A0"),
                ("r1", "r0", "u2!", "note ask KILLED"),
                ("r2", "r1", "u3 r1-c2?", "note note A2 KILLED"),
                ("r3", "r2", "u4", "Done"),
            ],
            2,
            "u1 A0 u2! r1-c1 =r1-c1 r1-c2 u3 =r1-c2 r2-c1 =r2-c1 r2-c2 =r2-c2 A2 u4 Done",
            id="a-picture-that-a-run-lost-as-it-asked",
        ),
        pytest.param(
            [
                ("r0", None, "u1 u2", "note A0"),
                ("r1", "r0", "u1#", "draw draw FAIL KILLED"),
                ("r2", "r1", "u3", "A2 KILLED"),
                ("r3", "r2", "u4", "note note A3 KILLED"),
                ("r4", "r3", "u5", "Done"),
            ],
            4,
            "u1# r1-c1 =r1-c1 r1-c2 =r1-c2 u3 A2 u4 r3-c1 =r3-c1 r3-c2 =r3-c2 A3 u5 Done",
            id="a-picture-where-the-model-reads-the-prompt-from-before-it",
        ),
        *(
            pytest.param(
                [
                    ("r0", None, "u1", "A0"),
                    ("r1", "r0", "u2", "note ask KILLED"),
                    ("r2", "r1", "r1-c2? u3", "draw A2 KILLED"),
                    ("r3", "r2", again, "note Done"),
                ],
                None,
                f"u1 A0 u2 r1-c1 =r1-c1 r1-c2 =r1-c2 {again} r3-c1 =r3-c1 Done",
                id=f"an-answer-posted-with-a-prompt-that-is-{how}",
            )
            for again, how in (("u3", "asked-again"), ("u3*", "edited"))
        ),
    ],
)
async def test_a_killed_run_is_stored_as_its_saved_twin(
    runs: list[tuple[str, str | None, str, str]], keep: int | None, stored: str
) -> None:
    killed, saved = await _both(runs, keep)

    assert killed.told() == stored
    assert killed.thread == saved.thread


@pytest.mark.parametrize("keep", [None, 1], ids=["whole", "compacted"])
@pytest.mark.parametrize(
    ("runs", "stored"),
    [
        pytest.param(
            [
                ("r1", "r0", "u2 r0-c2?", "draw A1 KILLED"),
                ("r2", "r1", "u2*", "send note Done KILLED"),
                ("r3", "r2", "u3", "Done"),
            ],
            f"{_TURN} r0-c2 u2* r2-c1 =r2-c1 +r2-c1 r2-c2 =r2-c2 Done u3 Done",
            id="edited-in-a-killed-run",
        ),
        pytest.param(
            [
                ("r1", "r0", "u2 r0-c2?", "send A1 KILLED"),
                ("r2", "r1", "u2*", "send Done"),
            ],
            f"{_TURN} r0-c2 u2* r2-c1 =r2-c1 +r2-c1 Done",
            id="edited-in-a-saved-run",
        ),
        pytest.param(
            [
                ("r1", "r0", "u2 r0-c2?", "note send A1"),
                ("r2", "r1", "u3", "note FAIL KILLED"),
                ("r3", "r2", "u2*", "draw Done KILLED"),
                ("r4", "r3", "u5", "Done"),
            ],
            f"{_TURN} r0-c2 u2* r3-c1 =r3-c1 Done u5 Done",
            id="edited-after-the-run-it-was-posted-to",
        ),
        pytest.param(
            [
                ("r1", "r0", "r0-c2? u2", "draw A1 KILLED"),
                ("r2", "r1", "u2*", "send Done KILLED"),
                ("r3", "r2", "u3", "Done"),
            ],
            f"{_TURN} r0-c2 =r0-c2 u2* r2-c1 =r2-c1 +r2-c1 Done u3 Done",
            id="an-answer-ahead-of-the-prompt",
        ),
    ],
)
async def test_a_call_stays_where_an_edit_takes_the_answer_posted_after_the_prompt(
    runs: list[tuple[str, str | None, str, str]], stored: str, keep: int | None
) -> None:
    played = _Played(keep=keep)
    for run in [("r0", None, "u1", "send ask"), *runs]:
        await played.run(*run)

    assert played.told() == stored


@pytest.mark.parametrize(
    "runs",
    [
        [("r1", "r0", "u2 u3", "note note A1 KILLED"), ("r2", "r1", "u2", "Done")],
        [
            ("r1", "r0", "u2", "note note A1 KILLED"),
            ("r2", "r1", "u3", "note A2 KILLED"),
            ("r3", "r2", "u2", "Done"),
        ],
    ],
    ids=["posted-with-it", "posted-after-it"],
)
async def test_a_prompt_asked_again_drops_an_answer_to_a_later_one_that_the_model_lost(
    runs: list[tuple[str, str | None, str, str]],
) -> None:
    played = _Played(keep=1)
    for run in [("r0", None, "u1", "A0"), *runs]:
        await played.run(*run)

    assert played.told() == "u1 A0 u2 Done"


@_STARTED
@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize("first", ["u1!", "u1@"], ids=["bytes", "linked"])
async def test_an_edit_keeps_its_new_picture_or_its_text_alone_where_no_store_has_that(
    first: str, keep: int, started: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not started:
        _saves_no_start(monkeypatch)
    played = _Played(keep=keep)
    await played.run("r0", None, first, "A0")
    await played.run("r1", "r0", "u1*! u3", "note note A1 KILLED")
    await played.run("r2", "r1", "u4", "Done")

    edited = "u1*!" if started else "u1*"
    assert played.told() == f"{edited} u3 r1-c1 =r1-c1 r1-c2 =r1-c2 A1 u4 Done"


@pytest.mark.parametrize("posted", ["u1", "u1@", "u1!"], ids=["text", "linked", "bytes"])
async def test_a_resume_reads_only_the_snapshot_of_its_run_and_keeps_an_older_picture(
    posted: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    played = _Played(keep=2)
    await played.run("r0", None, "u0", "A0")
    await played.run("r1", "r0", posted, "A1 KILLED")
    await played.run("r2", "r1", "u2", "note note A2 KILLED")
    reads = []
    held = DefaultStepStore.latest_snapshot

    async def counted(self: Any, *, run_id: str, **options: Any) -> Any:
        reads.append(run_id)
        return await held(self, run_id=run_id, **options)

    monkeypatch.setattr(DefaultStepStore, "latest_snapshot", counted)
    await played.run("r3", "r2", "u3", "Done")

    assert reads == ["r2"]
    assert played.told() == f"u0 A0 {posted} A1 u2 r2-c1 =r2-c1 r2-c2 =r2-c2 A2 u3 Done"


def _without(*places: int) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    return lambda held: [message for at, message in enumerate(held) if at not in places]


def _reworded(at: int) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    return lambda held: [
        {**message, "content": "reworded"} if n == at % len(held) else message
        for n, message in enumerate(held)
    ]


def _with_an_extra(at: int) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    extra = {"id": "extra", "role": "assistant", "content": "extra"}
    return lambda held: [*held[:at], extra, *held[at:]]


def _of_a_host(change: Callable[[list[dict[str, Any]]], list[dict[str, Any]]]) -> Any:
    """``change`` made to the messages, with the record of the run that saved them kept last."""

    def changed(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
        records = [m for m in held if m.get("activityType") == SAVED_RUN_ACTIVITY_TYPE]
        return [*change([m for m in held if m not in records]), *records]

    return changed


async def _changed(
    first: str,
    change: Any,
    keep: int | None,
    *,
    after_the_kill: bool = True,
    asked: str = "u1",
) -> list[_Played]:
    """Killed and saved, a thread that a host changes on one side of the run that is killed."""
    both = []
    for kills in (True, False):
        played = _Played(kills=kills, keep=keep)
        await played.run("r0", None, asked, first)
        if not after_the_kill:
            await played.host(change)
        await played.run("r1", "r0", "u2", "draw A1 KILLED")
        if after_the_kill:
            await played.host(change)
        await played.run("r2", "r1", "u3", "Done")
        both.append(played)
    return both


@pytest.mark.parametrize(
    ("change", "stored"),
    [
        pytest.param(_reworded(1), "u1 reworded u2 r1-c1 =r1-c1 A1 u3 Done", id="reworded"),
        pytest.param(_without(1), "u1 u2 r1-c1 =r1-c1 A1 u3 Done", id="removed"),
        pytest.param(_with_an_extra(0), "extra u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done", id="put-first"),
        pytest.param(_with_an_extra(1), "u1 extra A0 u2 r1-c1 =r1-c1 A1 u3 Done", id="put-between"),
    ],
)
@pytest.mark.parametrize("keep", [None, 1])
async def test_a_host_change_after_the_kill_stays(
    change: Any, stored: str, keep: int | None
) -> None:
    killed, saved = await _changed("A0", _of_a_host(change), keep)

    assert killed.told() == stored
    assert killed.thread == saved.thread


@pytest.mark.parametrize(
    ("change", "answer"),
    [(_reworded(-1), "reworded"), (_with_an_extra(99), "A0 extra")],
    ids=["reworded", "put-last"],
)
@pytest.mark.parametrize("keep", [None, 1])
async def test_a_host_change_of_the_last_message_outlasts_the_next_run(
    change: Any, answer: str, keep: int | None
) -> None:
    killed, saved = await _changed("draw A0", change, keep, after_the_kill=False)

    assert killed.told() == f"u1 r0-c1 =r0-c1 {answer} u2 r1-c1 =r1-c1 A1 u3 Done"
    assert killed.thread == saved.thread


def _less_pictures(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {**message, "content": message["content"][:1]}
        if isinstance(message.get("content"), list)
        else message
        for message in held
    ]


@pytest.mark.parametrize("after_the_kill", [True, False], ids=["since", "before"])
async def test_a_picture_that_a_host_took_out_stays_out_and_costs_no_step(
    after_the_kill: bool,
) -> None:
    both = await _changed("draw A0", _less_pictures, 1, after_the_kill=after_the_kill, asked="u1!")
    killed, saved = both

    assert killed.told() == "u1 r0-c1 =r0-c1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"
    assert saved.told() == killed.told()


def _less(role: str) -> Any:
    return _of_a_host(lambda held: [message for message in held if message["role"] != role])


@pytest.mark.parametrize("keep", [None, 1])
@pytest.mark.parametrize(
    ("first", "role"), [("send A0", "activity"), ("think draw A0", "reasoning")]
)
async def test_a_note_or_a_thought_that_a_host_took_out_stays_out(
    first: str, role: str, keep: int | None
) -> None:
    killed, saved = await _changed(first, _less(role), keep)

    assert killed.told() == "u1 r0-c1 =r0-c1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"
    assert killed.thread == saved.thread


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
