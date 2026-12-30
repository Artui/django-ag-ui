from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredSnapshot
from pydantic_ai.messages import (
    CapabilityLoadDeltaPart,
    CompactionPart,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,  # ty: ignore[deprecated]
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)

from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.with_prompts_ahead import with_prompts_ahead
from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_resume_that_answers_an_open_call import _APPROVED, _PURGE, _Purges
from tests.agent.test_a_resumed_thread_keeps_what_it_held import _posted, _Story
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import _run
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_BEGAN = ("r0", None, "u0", "A0")
_TOGETHER = [_BEGAN, ("r1", "r0", "u1 u2", "A1"), ("r2", "r1", "u3", "A2")]
_FAILED = [_BEGAN, ("r1", "r0", "u1", "FAIL"), ("r2", "r1", "u2", "A1"), ("r3", "r2", "u3", "A2")]

_threads = pytest.mark.parametrize("turns", [_TOGETHER, _FAILED], ids=["together", "failed"])
_keeps = pytest.mark.parametrize("keep", [None, 1, 2, 3])
_logs = pytest.mark.parametrize("logged", [True, False], ids=["logged", "steps-only"])
_ends = pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])


class _Told(_Story):
    """A story that keeps what its model was sent last."""

    def __init__(self, user: Any, **options: Any) -> None:
        super().__init__(user, **options)
        self.sent: list[ModelMessage] = []

    async def _stream(self, messages: Any, info: Any) -> Any:
        self.sent = list(messages)
        async for step in super()._stream(messages, info):
            yield step

    def read(self) -> list[str]:
        """The prompts and answers the model was sent, without a summary of older ones."""
        parts = [part for message in self.sent for part in message.parts]
        return [str(p.content) for p in parts if isinstance(p, UserPromptPart | TextPart)]

    async def ask(self, posted: str, source: str) -> str:
        """Post ``posted`` to the run ``source``, which the model answers with ``A9``."""
        self._left, self.sent, self.store.killed = ["A9"], [], False
        if self._runs is not None:
            self._runs.killed = False
        return await _run(self._view, "r9", *map(_posted, posted.split()), source=source)


async def _told(
    turns: Sequence[tuple[Any, ...]], *, logged: bool, keep: int | None, killed: bool
) -> _Told:
    story = _Told(await _user_named("teller"), logged=logged, keep=keep, adds=())
    for run, source, posted, script in turns:
        await story.turn(run, source, posted, script, killed=killed and run == turns[-1][0])
    return story


@_threads
@_keeps
@_logs
@_ends
@pytest.mark.parametrize(
    ("posted", "row", "read"),
    [
        ("u1*", "u0 A0 u1* A9", ["u0", "A0", "u1 edited"]),
        ("u1", "u0 A0 u1 A9", ["u0", "A0", "u1"]),
        ("u2*", "u0 A0 u1 u2* A9", ["u0", "A0", "u1", "u2 edited"]),
        ("u1* u4", "u0 A0 u1* u4 A9", ["u0", "A0", "u1 edited", "u4"]),
    ],
    ids=["edited", "resent", "edited-second", "edited-ahead-of-a-new-one"],
)
async def test_a_prompt_that_others_followed_is_asked_again_with_only_what_came_before_it(
    turns: Any,
    keep: int | None,
    logged: bool,
    killed: bool,
    posted: str,
    row: str,
    read: list[str],
) -> None:
    story = await _told(turns, logged=logged, keep=keep, killed=killed)

    body = await story.ask(posted, turns[-1][0])

    assert "RUN_FINISHED" in body
    assert story.told() == row
    # A compaction may still leave out an older turn, and tells of none that was cut.
    assert story.read() == [said for said in read if keep is None or said in story.read()]
    assert story.read()[-1] == read[-1]
    assert not any(gone in str(story.sent) for gone in ("u3", "A1", "A2"))


@_threads
@_keeps
@_logs
@_ends
async def test_an_unedited_prompt_ahead_of_a_new_one_keeps_its_place_and_what_followed_it(
    turns: Any, keep: int | None, logged: bool, killed: bool
) -> None:
    story = await _told(turns, logged=logged, keep=keep, killed=killed)

    assert "RUN_FINISHED" in await story.ask("u1 u4", turns[-1][0])

    assert story.told() == "u0 A0 u1 u2 A1 u3 A2 u4 A9"
    assert story.read()[-2:] == ["u1", "u4"]
    if keep is None:
        assert story.read()[:-2] == ["u0", "A0", "u1", "u2", "A1", "u3", "A2"]


@_keeps
@_ends
async def test_a_prompt_with_no_record_is_refused_where_a_compaction_dropped_it(
    keep: int | None, killed: bool
) -> None:
    story = await _told(_TOGETHER, logged=False, keep=keep, killed=killed)
    await saved_by_an_older_release()
    before = story.told()

    body = await story.ask("u1*", "r2")

    assert ("RUN_ERROR" in body) is True
    assert ("was compacted out of" in body) is (keep in (1, 2, 3))
    assert ("is not named in" in body) is (keep is None)
    assert story.told() == before


async def test_a_resend_that_fails_before_a_reply_leaves_a_run_to_resume_if_a_turn_is_ahead() -> (
    None
):
    story = await _told(_TOGETHER, logged=True, keep=None, killed=False)
    await story.turn("r3", "r2", "u1*", "FAIL")
    await story.turn("r4", "r3", "u4", "A4")

    assert story.told() == "u0 A0 u1* u4 A4"
    assert story.read() == ["u0", "A0", "u1 edited", "u4"]


async def test_a_calls_answer_stays_ahead_of_the_prompt_that_is_asked_again() -> None:
    turns = [("r0", None, "u0", "note A0"), ("r1", "r0", "u1 u2", "note A1")]
    story = await _told(turns, logged=True, keep=1, killed=False)

    assert "RUN_FINISHED" in await story.ask("u1*", "r1")

    assert story.told() == "u0 note A0 u1* A9"
    assert "c2" not in str(story.sent)


async def test_the_thread_the_model_reads_again_is_as_untrusted_as_a_posted_one() -> None:
    story = _Told(await _user_named("teller"), logged=True, keep=2, adds=())
    source = {"type": "url", "value": "s3://private/a.png", "mimeType": "image/png"}
    linked = [{"type": "text", "text": "u0"}, {"type": "image", "source": source}]
    story._left = ["A0"]
    await _run(story._view, "r0", {**_posted("u0"), "content": linked})
    for run in _TOGETHER[1:]:
        await story.turn(*run)

    assert "RUN_FINISHED" in await story.ask("u1*", "r2")

    assert story.read()[-1] == "u1 edited"
    assert "u0" in str(story.read())
    assert "s3://private" not in str(story.sent)


async def test_a_capability_revoked_before_a_compaction_stays_revoked() -> None:
    story = await _told(_TOGETHER, logged=True, keep=2, killed=False)
    revoked = CapabilityLoadDeltaPart(unloaded=["billing"], reloadable=False)
    (part,) = ModelMessagesTypeAdapter.dump_python([ModelRequest(parts=[revoked])], mode="json")
    async for step in StoredSnapshot.objects.filter(run_id="r2"):
        step.messages[-2]["parts"] += part["parts"]
        await step.asave()

    assert "RUN_FINISHED" in await story.ask("u1*", "r2")

    assert "Capability 'billing' was unloaded" in story.read()[-2]


async def test_a_prompt_the_host_took_out_of_a_compacted_thread_can_still_be_sent_again() -> None:
    story = await _told(_TOGETHER, logged=True, keep=2, killed=False)
    held = story.store.rows["t1"]
    left = [message for message in held.messages if _name(message) != "u1"]
    story.store.rows["t1"] = replace(held, messages=left)

    assert "RUN_FINISHED" in await story.ask("u1*", "r2")

    assert story.read()[-1] == "u1 edited"
    assert story.told().endswith("u1* A9")


def _name(message: Any) -> str:
    return message["id"] if isinstance(message, dict) else message.id


@pytest.mark.parametrize("runs", [None, DefaultRunStore()], ids=["steps", "runs"])
@pytest.mark.parametrize("text", ["ask first", "ask first, edited"], ids=["unchanged", "edited"])
async def test_an_approval_with_the_first_of_two_prompts_that_led_to_its_call_is_refused(
    runs: Any, text: str
) -> None:
    thread = _Purges(await _user_named("approver"), _PURGE, run_store=runs)
    await thread.post("first", _user("u1", "ask first"), _user("u2", "purge it"))
    row = thread.row

    response = await thread.answered(
        "second", _user("u1", text), answers=[_APPROVED], source="first"
    )

    error = "a prompt sent again takes back the call it asked for"
    assert response.status_code == 400
    assert json.loads(response.content) == {
        "error": error,
        "calls": ["c-purge"],
        "thread_id": "t1",
    }
    assert (thread.ran, thread.row) == ([], row)


def _asked(*names: str, ahead: Sequence[Any] = ()) -> ModelRequest:
    prompts = [UserPromptPart(name) for name in names]
    held = [asdict(ClientPrompt.of(p, str(p.content), {"file": p.content})) for p in prompts]
    parts = [*ahead, *prompts]
    return ModelRequest(parts=parts, metadata={ClientPrompt.KEY: held})


def _answered(text: str) -> ModelResponse:
    return ModelResponse(parts=[TextPart(text)])


def test_the_results_of_a_request_stay_when_its_first_prompt_is_sent_again() -> None:
    result = ToolReturnPart(tool_name="note", content="noted", tool_call_id="c1")
    retry = RetryPromptPart(content="again", tool_name="note", tool_call_id="c2")  # ty: ignore[deprecated]
    loose = RetryPromptPart(content="say more")  # ty: ignore[deprecated]
    history = [_answered("A0"), _asked("u1", "u2", ahead=[result, retry, loose])]

    kept = with_prompts_ahead(history, "u1")

    assert kept is not None
    assert kept[:1] == history[:1]
    assert [part for message in kept[1:] for part in message.parts] == [result, retry]


def test_a_summary_with_no_answer_after_it_may_tell_of_what_is_cut() -> None:
    summary = ModelRequest(parts=[CompactionPart(content="A summary.")])

    assert with_prompts_ahead([summary, _asked("u1", "u2")], "u2") is None
    assert with_prompts_ahead([summary, _answered("A0"), _asked("u1", "u2")], "u2") is not None


def test_a_capability_revoked_in_what_is_cut_stays_revoked() -> None:
    revoked = CapabilityLoadDeltaPart(unloaded=["billing"], reloadable=False)
    history = [_asked("u0"), _answered("A0"), _asked("u1"), ModelRequest(parts=[revoked])]

    kept = with_prompts_ahead(history, "u1")

    assert kept is not None
    parts = [part for message in kept for part in message.parts]
    assert [p.unloaded for p in parts if isinstance(p, CapabilityLoadDeltaPart)] == [["billing"]]
