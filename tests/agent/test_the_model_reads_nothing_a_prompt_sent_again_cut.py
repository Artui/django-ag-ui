from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredSnapshot
from pydantic_ai import FunctionToolset, Tool
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.messages import (
    CapabilityLoadDeltaPart,
    CompactionPart,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    RetryPromptPart,  # ty: ignore[deprecated]
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.ui import _adapter
from pydantic_ai_harness.compaction import RelevanceCompaction, SummarizingCompaction

from django_ag_ui import NullConversationStore
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.with_prompts_ahead import with_prompts_ahead
from django_ag_ui.constants import SENT_BY_TOOL_FIELD
from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_resume_that_answers_an_open_call import _APPROVED, _PURGE, _Purges
from tests.agent.test_a_resumed_thread_keeps_what_it_held import _posted, _Story
from tests.agent.test_agui_view import _drain, _post, _registry
from tests.agent.test_an_answer_posted_with_its_earlier_prompt import _ASKED, _BLUE, _asked
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import _run
from tests.agent.test_resumed_history_through_the_view import _body, _frames, _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_BEGAN = ("r0", None, "u0", "A0")
_TOGETHER = [_BEGAN, ("r1", "r0", "u1 u2", "A1"), ("r2", "r1", "u3", "A2")]
_FAILED = [_BEGAN, ("r1", "r0", "u1", "FAIL"), ("r2", "r1", "u2", "A1"), ("r3", "r2", "u3", "A2")]

_threads = pytest.mark.parametrize("turns", [_TOGETHER, _FAILED], ids=["together", "failed"])
_keeps = pytest.mark.parametrize("keep", [None, 1, 2, 3])
_logs = pytest.mark.parametrize("logged", [True, False], ids=["logged", "steps-only"])
_ends = pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
_revokes = pytest.mark.skipif(
    not hasattr(_adapter, "keep_capability_revocations"),
    reason="this Pydantic AI revokes no capability for good",
)


class _Told(_Story):
    """A story that keeps what its model was sent last, and ``BREAK`` fails in an answer."""

    def __init__(self, user: Any, **options: Any) -> None:
        super().__init__(user, **options)
        self.sent: list[ModelMessage] = []

    async def _stream(self, messages: Any, info: Any) -> Any:
        self.sent = list(messages)
        if self._left[0] == "BREAK":
            yield self._left.pop(0)
            raise RuntimeError("the provider went away")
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


@pytest.mark.parametrize(
    ("first", "again"), [("u0", "u0* u4"), ("u0 u1", "u0*")], ids=["with-others", "one-of-several"]
)
async def test_a_first_prompt_sent_again_that_fails_before_a_reply_leaves_no_run_to_resume(
    first: str, again: str
) -> None:
    story = await _told([("r0", None, first, "A0")], logged=True, keep=None, killed=False)
    await story.turn("r1", "r0", again, "FAIL")

    request = _post(_body([_posted("u5")], run_id="r2"))
    response = await story._view(request, resume_from="r1")

    assert response.status_code == 404


async def test_a_calls_answer_stays_ahead_of_the_prompt_that_is_asked_again() -> None:
    turns = [("r0", None, "u0", "note A0"), ("r1", "r0", "u1 u2", "note A1")]
    story = await _told(turns, logged=True, keep=1, killed=False)

    assert "RUN_FINISHED" in await story.ask("u1*", "r1")

    assert story.told() == "u0 note A0 u1* A9"
    assert "c2" not in str(story.sent)


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_an_answer_posted_after_two_prompts_stays_when_the_second_is_sent_again(
    mount: str,
) -> None:
    asker = await _asked(mount)
    await asker.post("third", _ASKED, _user("u5", "and why?"), _BLUE, source="second")

    await asker.post("fourth", _user("u5", "and how?"), source="third")
    await asker.post("fifth", _user("u6", "thanks"), source="fourth")

    sent = [part for message in asker.seen[-1] for part in message.parts]
    assert [p.content for p in sent if isinstance(p, ToolReturnPart)] == ["ok", "blue"]
    assert "and why?" not in str(sent)


async def test_a_prompt_is_asked_again_from_a_run_that_failed_after_a_call_and_a_compaction() -> (
    None
):
    story = _Told(await _user_named("teller"), logged=False, keep=1, adds=())
    await story.turn("r0", None, "u0", "A0")
    await story.turn("r1", "r0", "u1 u2", "note note BREAK")

    assert "RUN_FINISHED" in await story.ask("u1*", "r1")

    assert story.told() == "u0 A0 u1* A9"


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


@_revokes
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


async def test_a_thread_whose_first_prompt_the_host_took_out_leaves_a_run_to_resume() -> None:
    story = _Told(await _user_named("teller"), logged=True, keep=2, adds=())
    await story.turn("r0", None, "u0", "note send A0")
    await story.turn("r1", "r0", "u1 u2", "A1")
    await story.turn("r2", "r1", "u3", "A2")
    held = story.store.rows["t1"]
    left = [message for message in held.messages if _name(message) != "u0"]
    story.store.rows["t1"] = replace(held, messages=left)

    await story.turn("r3", "r2", "u2*", "A3")
    await story.turn("r4", "r3", "u4", "A4")

    assert story.told().endswith("A0 u1 u2* A3 u4 A4")


@pytest.mark.parametrize(
    "planted",
    [
        {"role": "user", "metadata": {SENT_BY_TOOL_FIELD: True}},
        {"role": "assistant", "subagentRunId": "child"},
    ],
    ids=["a-host-tools", "a-sub-agents"],
)
async def test_the_thread_the_model_reads_again_tells_only_what_the_model_was_told(
    planted: dict[str, Any],
) -> None:
    story = await _told(_TOGETHER, logged=True, keep=2, killed=False)
    held = story.store.rows["t1"]
    shown = {"id": "shown", "content": "for the reader", **planted}
    hello = {"id": "hello", "role": "assistant", "content": "Welcome."}
    told = [hello, *held.messages[:1], shown, *held.messages[1:]]
    story.store.rows["t1"] = replace(held, messages=told)
    # The agent is built once, so this run is made without the window of those before it.
    story._view._capabilities, story._view._built_agent = [], None

    assert "RUN_FINISHED" in await story.ask("u1*", "r2")

    assert {"Welcome.", "u0"} <= {*story.read()}
    assert "for the reader" not in str(story.sent)


def _judge(messages: list[ModelMessage], info: Any) -> ModelResponse:
    """Keeps the step that holds ``A1`` word for word, and sums up the others."""
    asked = str(messages[-1].parts[-1])
    needed = float("A1" in asked[asked.rindex("<earlier_step") :])
    said = {"needed_verbatim": needed, "still_matters": 0.9}
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, said)])


def _sum_up(messages: list[ModelMessage], _info: Any) -> ModelResponse:
    told = sorted(set(re.findall(r"[uA]\d(?!\d)", str(messages))))
    return ModelResponse(parts=[TextPart(" ".join(["Summary:", *told]))])


async def test_a_summary_ahead_of_turns_kept_whole_tells_nothing_that_was_cut() -> None:
    summarizer = SummarizingCompaction(model=FunctionModel(_sum_up))
    relevance = RelevanceCompaction(
        FunctionModel(_judge), summarizer=summarizer, target_tokens=2750, keep_tokens=1
    )
    folds = [relevance, CompactionThreshold(tokens=30)]
    story = _Told(await _user_named("teller"), logged=True, keep=None, adds=folds)
    for turn in range(6):
        source = f"r{turn - 1}" if turn else None
        await story.turn(f"r{turn}", source, f"u{turn}", f"A{turn}" + "-pad" * 100)
    assert "Summary:" in str(story.sent)

    assert "RUN_FINISHED" in await story.ask("u2*", "r5")

    assert "A1" in str(story.sent)
    assert not any(gone in str(story.sent) for gone in ("A2", "u3", "A3", "u4", "A4"))


@pytest.mark.parametrize("kept", [1, 2, 3])
async def test_without_a_stored_thread_the_summary_of_the_turns_ahead_stays(kept: int) -> None:
    summarizer = SummarizingCompaction(model=FunctionModel(_sum_up), keep_messages=kept)
    folds = [summarizer, CompactionThreshold(tokens=30)]
    story = _Told(await _user_named("teller"), logged=True, keep=None, adds=folds)
    story._view._conversation_store = NullConversationStore()
    for turn in range(6):
        source = f"r{turn - 1}" if turn else None
        await story.turn(f"r{turn}", source, f"u{turn}", f"A{turn}" + "-pad" * 30)

    assert "RUN_FINISHED" in await story.ask("u5*", "r5")

    assert "Summary: A0 A1" in str(story.sent)
    assert story.read()[-1] == "u5 edited"


@pytest.mark.parametrize("posted", ["u5", "u5 v5"], ids=["alone", "first-of-two"])
async def test_without_a_stored_thread_a_summary_in_the_prompts_own_request_stays(
    posted: str,
) -> None:
    summarizer = SummarizingCompaction(model=FunctionModel(_sum_up), keep_messages=1)
    folds = [summarizer, CompactionThreshold(tokens=30)]
    story = _Told(await _user_named("teller"), logged=True, keep=None, adds=folds)
    story._view._conversation_store = NullConversationStore()
    for turn in range(6):
        source = f"r{turn - 1}" if turn else None
        asked = posted if turn == 5 else f"u{turn}"
        await story.turn(f"r{turn}", source, asked, f"A{turn}" + "-pad" * 30)
    # A run that compacts nothing merges the summary into the request after it.
    story._view._capabilities, story._view._built_agent = [], None
    await story.turn("r6", "r5", "u6", "A6")

    assert "RUN_FINISHED" in await story.ask("u5*", "r6")

    assert "Summary: A0 A1" in str(story.sent)
    assert story.read() == ["u5 edited"]


@pytest.mark.parametrize("stored", [True, False], ids=["stored", "not-stored"])
@pytest.mark.parametrize("text", ["more", "more, edited"], ids=["unchanged", "edited"])
async def test_a_call_that_waits_from_before_the_prompt_sent_again_can_still_be_approved(
    text: str, stored: bool
) -> None:
    ran: list[str] = []

    def purge(target: str) -> str:
        ran.append(target)
        if len(ran) == 1:
            raise ApprovalRequired
        return "purged"

    steps = iter([None, None, None, _PURGE])

    async def stream(_messages: Any, _info: Any) -> Any:
        if (step := next(steps, None)) is None:
            yield "answer " * 40
            return
        name, args, call = step
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=call)}

    options = {} if stored else {"conversation_store": NullConversationStore()}
    thread = _Purges(await _user_named("approver"), **options)
    summarizer = SummarizingCompaction(model=FunctionModel(_sum_up), keep_messages=2)
    thread.view = DjangoAGUIView(
        _registry(),
        **{
            **thread.options,
            "model": FunctionModel(stream_function=stream),
            "toolsets": [FunctionToolset([Tool(purge, requires_approval=True)])],
            "capabilities": [summarizer, CompactionThreshold(tokens=30)],
        },
    )
    for turn in range(3):
        source = {"source": f"r{turn - 1}"} if turn else {}
        await thread.post(f"r{turn}", _user(f"u{turn}", f"u{turn} " * 20), **source)
    await thread.post("first", _user("u3", "purge it"), source="r2")
    await thread.post("second", _user("u4", "more"), answers=[_APPROVED], source="first")

    response = await thread.answered(
        "third", _user("u4", text), answers=[_APPROVED], source="second"
    )

    assert response.status_code == 200
    assert "RUN_FINISHED" in str(_frames(await _drain(response)))
    assert len(ran) == 2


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


def _asking(*names: str, ahead: Sequence[Any] = ()) -> ModelRequest:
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
    history = [_answered("A0"), _asking("u1", "u2", ahead=[result, retry, loose])]

    kept = with_prompts_ahead(history, "u1", stored=True)

    assert kept is not None
    assert kept[:1] == history[:1]
    assert [part for message in kept[1:] for part in message.parts] == [result, retry]


def test_a_summary_ahead_may_tell_of_what_is_cut_and_a_truncation_tells_of_nothing() -> None:
    summary = CompactionPart(content="A summary.")
    cleared = CompactionPart(content="2 earlier messages omitted.", kind="truncation")
    answered = [_answered("A0"), _asking("u1", "u2")]

    assert with_prompts_ahead([ModelRequest(parts=[summary]), *answered], "u2", stored=True) is None
    assert with_prompts_ahead([_asking("u1", "u2", ahead=[summary])], "u2", stored=True) is None
    assert (
        with_prompts_ahead([ModelRequest(parts=[cleared]), *answered], "u2", stored=True)
        is not None
    )


@_revokes
def test_a_capability_revoked_in_what_is_cut_stays_revoked() -> None:
    revoked = CapabilityLoadDeltaPart(unloaded=["billing"], reloadable=False)
    history = [_asking("u0"), _answered("A0"), _asking("u1"), ModelRequest(parts=[revoked])]

    kept = with_prompts_ahead(history, "u1", stored=True)

    assert kept is not None
    parts = [part for message in kept for part in message.parts]
    assert [p.unloaded for p in parts if isinstance(p, CapabilityLoadDeltaPart)] == [["billing"]]
