from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.compaction import SlidingWindowCompaction

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_a_note_of_a_run_killed_before_its_save import _DyingStepStore
from tests.agent.test_a_note_the_log_of_a_killed_run_holds import _LostRuns
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore
from tests.agent.test_agui_view import _registry
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import _AddsAPrompt, _image, _run
from tests.agent.test_resumed_history_through_the_view import _row, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_LOGS = pytest.mark.parametrize("logged", [True, False], ids=["logged", "steps-only"])


class _Story:
    """A thread told in short: a prompt is its id, with ``*`` for an edit and ``!`` for a file, and
    a turn's script names the tools its model calls, then its answer, or ``FAIL``.
    """

    def __init__(
        self, user: Any, *, logged: bool, keep: int | None, adds: Sequence[AbstractCapability[Any]]
    ) -> None:
        self.store = _KilledStore()
        self._runs = _LostRuns() if logged else None
        self._left: list[str] = []
        self._calls = 0
        toolset: FunctionToolset[Any] = FunctionToolset()
        toolset.tool_plain(lambda: "noted", name="note")

        @toolset.tool
        def send(ctx: RunContext[Any]) -> str:
            for queued in ("more", "again"):
                ctx.enqueue(f"{queued} {ctx.tool_call_id}")
            return "sent"

        window = [] if keep is None else [SlidingWindowCompaction(keep_messages=keep)]
        folds = [*window, CompactionThreshold(tokens=30)] if window else []
        self._view = DjangoAGUIView(
            _registry(),
            model=FunctionModel(stream_function=self._stream),
            step_store=self._step_store,
            conversation_store=self.store,
            run_store=self._runs,
            get_user=lambda _request: user,
            capabilities=[*adds, *folds],
            toolsets=[toolset],
        )

    def _step_store(self, request: Any) -> _DyingStepStore:
        self.steps = _DyingStepStore(request)
        return self.steps

    async def _stream(self, _messages: Any, _info: Any) -> Any:
        step = self._left.pop(0)
        if step == "FAIL":
            self.steps.gone = self.store.killed
            raise RuntimeError("the provider went away")
        if step not in ("note", "send"):
            yield step
            return
        self._calls += 1
        yield {0: DeltaToolCall(name=step, json_args="{}", tool_call_id=f"c{self._calls}")}

    async def turn(
        self, run: str, source: str | None, posted: str, script: str, *, killed: bool = False
    ) -> None:
        self._left = script.split()
        self.store.killed = killed
        if self._runs is not None:
            self._runs.killed = killed
        await _run(self._view, run, *map(_posted, posted.split()), source=source)
        assert not self._left, f"{run} was refused"

    def ids(self) -> list[str]:
        return [message["id"] for message in _row(self.store) if message["role"] == "assistant"]

    def told(self) -> str:
        """The stored thread, a prompt as it is posted and what a tool enqueued after a ``+``."""
        return " ".join(told for message in _row(self.store) if (told := _told(message)))


def _posted(prompt: str) -> dict[str, Any]:
    name = prompt.rstrip("*!")
    content: Any = " ".join([name, *["edited"] * prompt.count("*")])
    if prompt.endswith("!"):
        content = [_image()]
    return {"id": name, "role": "user", "content": content, "metadata": {"file": name}}


def _told(message: dict[str, Any]) -> str:
    if message["role"] == "user":
        content = message["content"]
        if not isinstance(content, str):
            return f"{message['id']}!"
        return message["id"] + "*" * content.count("edited")
    if message["role"] == "activity":
        return "".join(
            f"+{queued['content'].split()[0]}" for queued in message["content"]["messages"]
        )
    calls = [call["function"]["name"] for call in message.get("toolCalls") or ()]
    return " ".join(calls) or (message["content"] if message["role"] == "assistant" else "")


async def _story(
    turns: Sequence[tuple[Any, ...]],
    *,
    logged: bool = True,
    keep: int | None = None,
    adds: Sequence[AbstractCapability[Any]] = (),
) -> _Story:
    story = _Story(await _user_named("teller"), logged=logged, keep=keep, adds=adds)
    for run, source, posted, script, *killed in turns:
        await story.turn(run, source, posted, script, killed=bool(killed))
    return story


_KILLED = True


@_LOGS
@pytest.mark.parametrize("first", ["u1", "u1!"])
async def test_an_answer_keeps_its_id_where_a_capability_adds_a_prompt(
    first: str, logged: bool
) -> None:
    story = await _story([("r0", None, first, "A1")], logged=logged, adds=[_AddsAPrompt()])
    held = story.ids()

    await story.turn("r1", "r0", "u2", "A2")

    assert story.ids()[:1] == held


@_LOGS
@pytest.mark.parametrize("last", ["u3", "u3 u4"])
@pytest.mark.parametrize("first", ["u0*", "u0"])
async def test_what_a_tool_enqueued_in_a_failed_run_is_stored_by_the_next(
    first: str, last: str, logged: bool
) -> None:
    turns = [
        ("r0", None, "u0", "A1"),
        ("r1", "r0", f"{first} u1", "A2"),
        ("r2", "r1", "u2", "send note FAIL"),
        ("r3", "r2", last, "A4"),
    ]

    story = await _story(turns, logged=logged)

    answered = "u0* u1" if first == "u0*" else "u0 A1 u1"
    assert story.told() == f"{answered} A2 u2 send +more +again note {last} A4"


@_LOGS
@pytest.mark.parametrize("keep", [1, 2, 4])
async def test_an_edit_after_a_compaction_keeps_the_answer_of_a_prompt_that_was_posted_again(
    keep: int, logged: bool
) -> None:
    turns = [
        ("r0", None, "u2", "A1"),
        ("r2", "r0", "u2 u3", "A2"),
        ("r3", "r2", "u3*", "A3"),
    ]

    story = await _story(turns, logged=logged, keep=keep)

    assert story.told() == "u2 A1 u3* A3"


@_LOGS
async def test_an_inner_edit_after_a_compaction_keeps_the_answer_before_it(logged: bool) -> None:
    turns = [
        ("r0", None, "u1 u2", "A1"),
        ("r1", "r0", "u3", "A2"),
        ("r2", "r1", "u3*", "A3"),
        ("r3", "r2", "u5", "A4"),
        ("r4", "r3", "u3*", "A5"),
    ]

    story = await _story(turns, logged=logged, keep=1)

    assert story.told() == "u1 u2 A1 u3* A5"


@pytest.mark.parametrize("last", ["u5", "u4", "u5 u6"])
async def test_an_edit_in_the_first_of_two_killed_runs_drops_what_the_thread_held(
    last: str,
) -> None:
    turns = [
        ("r0", None, "u1 u2", "A1"),
        ("r1", "r0", "u1*", "A2", _KILLED),
        ("r2", "r1", "u4", "note FAIL", _KILLED),
        ("r3", "r2", last, "A4"),
    ]

    story = await _story(turns)

    assert story.told() == f"u1* A2 {'' if last == 'u4' else 'u4 note '}{last} A4"


async def test_a_prompt_asked_again_keeps_what_a_tool_enqueued_in_an_earlier_killed_run() -> None:
    turns = [
        ("r0", None, "u1", "A1"),
        ("r1", "r0", "u1*", "send FAIL", _KILLED),
        ("r2", "r1", "u1* u3", "A3", _KILLED),
        ("r3", "r2", "u3", "A4"),
    ]

    story = await _story(turns)

    assert story.told() == "u1* send +more +again u3 A4"


async def test_what_a_tool_enqueued_goes_with_the_killed_edit_that_a_later_one_replaced() -> None:
    turns = [
        ("r0", None, "u1", "send FAIL"),
        ("r1", "r0", "u1*", "send A2", _KILLED),
        ("r2", "r1", "u1**", "FAIL"),
    ]

    story = await _story(turns)

    assert story.told() == "u1**"


@_LOGS
async def test_a_branch_drops_the_other_ones_prompt_after_a_result_a_message_follows(
    logged: bool,
) -> None:
    turns = [
        ("r0", None, "u1!", "send note FAIL"),
        ("r1", "r0", "u2!", "A2"),
        ("r2", "r0", "u4!", "A4"),
    ]

    story = await _story(turns, logged=logged, adds=[_AddsAPrompt()])

    assert "u2!" not in story.told()


@_LOGS
@pytest.mark.parametrize("keep", [1, 2, 4])
async def test_the_answer_of_a_prompt_a_compaction_folded_away_stays(
    keep: int, logged: bool
) -> None:
    turns = [
        ("r0", None, "u1 u2", "A1"),
        ("r1", "r0", "u3 u4", "FAIL"),
        ("r2", "r1", "u4* u6", "send A3", _KILLED),
        ("r3", "r2", "u7", "send FAIL"),
    ]

    story = await _story(turns, logged=logged, keep=keep)

    assert "send +more +again A3 u7 send" in story.told()


@pytest.mark.parametrize("keep", [None, 1, 2, 4])
async def test_what_a_tool_enqueued_for_a_prompt_that_was_edited_goes_with_its_answer(
    keep: int | None,
) -> None:
    turns = [
        ("r0", None, "u1!", "send A1"),
        ("r1", "r0", "u1*", "send FAIL", _KILLED),
        ("r2", "r1", "u4", "A3"),
    ]

    story = await _story(turns, keep=keep)

    assert story.told() == "u1* send +more +again u4 A3"


@pytest.mark.parametrize(
    "turns",
    [
        [
            ("r0", None, "u1", "note note A1", _KILLED),
            ("r1", "r0", "u1 u2", "note A2", _KILLED),
            ("r2", "r1", "u3 u4", "note FAIL"),
        ],
        [
            ("r0", None, "u1 u2", "A1", _KILLED),
            ("r1", "r0", "u3 u4", "note FAIL", _KILLED),
            ("r2", "r1", "u5 u6", "note A3"),
        ],
    ],
)
@pytest.mark.parametrize("keep", [1, 2, 4])
async def test_a_run_after_killed_ones_is_saved_where_a_compaction_folded_them(
    turns: Any, keep: int
) -> None:
    story = await _story(turns, logged=False, keep=keep)

    assert turns[-1][2] in story.told()


async def test_what_a_tool_enqueued_goes_with_the_file_prompt_a_killed_run_edited() -> None:
    turns = [
        ("r0", None, "u1 u2", "note FAIL"),
        ("r1", "r0", "u3!", "send A2"),
        ("r2", "r1", "u3*", "send FAIL", _KILLED),
        ("r3", "r2", "u5 u6", "send A3"),
    ]

    story = await _story(turns)

    assert story.told() == "u1 u2 note u3* send +more +again u5 u6 send +more +again A3"


@_LOGS
@pytest.mark.parametrize("keep", [1, 2, 4])
async def test_an_edit_of_the_first_prompt_after_a_compaction_starts_the_thread_again(
    keep: int, logged: bool
) -> None:
    turns = [
        ("r0", None, "u1 u2", "send note A1"),
        ("r1", "r0", "u3", "send FAIL"),
        ("r2", "r1", "u1*", "A2"),
    ]

    story = await _story(turns, logged=logged, keep=keep)

    assert story.told() == "u1* A2"


@_LOGS
@pytest.mark.parametrize("keep", [1, 2, 4])
async def test_a_branch_after_a_compaction_drops_the_turns_the_thread_took_since(
    keep: int, logged: bool
) -> None:
    turns = [
        ("r0", None, "u1", "send FAIL"),
        ("r1", "r0", "u2", "send A1"),
        ("r2", "r1", "u3", "A2"),
        ("r3", "r2", "u4", "A3"),
        ("r4", "r2", "u5 u6", "note note A4"),
        ("r5", "r0", "u7 u8", "note A5"),
    ]

    story = await _story(turns, logged=logged, keep=keep)

    assert story.told() == "u1 send +more +again u7 u8 note A5"


async def test_a_snapshot_holds_the_threads_prompts_once() -> None:
    chain = [(f"r{at}", f"r{at - 1}" if at else None, f"u{at}", "note A") for at in range(5)]
    story = await _story(chain, logged=False)

    snapshot = await story.steps.latest_snapshot(run_id="r4")

    lists = [m for m in snapshot.messages if "django_ag_ui_thread_prompts" in (m.metadata or {})]
    assert len(lists) == 1
