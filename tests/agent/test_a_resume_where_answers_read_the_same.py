from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import RunContext, ToolReturn
from pydantic_ai.messages import ModelMessage

from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _sliding, _Thread
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _user,
    _user_named,
)
from tests.agent.test_tool_messages_are_stored import said

pytestmark = pytest.mark.django_db(transaction=True)


class _Answering(_Thread):
    """A thread with no compaction, whose runs answer what the test says."""

    def __init__(self, user: Any) -> None:
        super().__init__(user, _sliding(), capabilities=[])
        self._answer = ""

    async def _stream(self, messages: list[ModelMessage], info: Any) -> Any:
        async for delta in super()._stream(messages, info):
            yield self._answer if isinstance(delta, str) else delta

    async def run(
        self,
        name: str,
        prompt: str,
        answer: str = "",
        *,
        source: str | None = None,
        calls: bool = False,
        killed: bool = False,
    ) -> None:
        """Run ``prompt`` after ``source``, or after what the thread holds before it."""
        self._answer = answer
        before = self.row if source is None and "t1" in self.store.rows else []
        ids = [message["id"] for message in before]
        before = before[: ids.index(prompt)] if prompt in ids else before
        posted = [*before, _user(prompt, prompt)]
        notes = [[]] if calls else []
        options = {"notes": notes, "killed": killed, "fails": not answer}
        await self.turn(name, source=source, posted=posted, **options)

    @property
    def stored(self) -> list[str]:
        """Each message of the thread in short: a text, or a call or its result by the call's id."""
        _assert_no_id_twice(self.row)
        out: list[str] = []
        for message in self.row:
            if message["role"] == "tool":
                out.append(f"result {message['toolCallId']}")
                continue
            out += [f"call {call['id']}" for call in message.get("toolCalls") or ()]
            out += [message["content"]] if message.get("content") else []
        return out


class _Saying(_Thread):
    """A thread whose tool also streams the user a message."""

    def _look(self, ctx: RunContext[Any]) -> Any:
        sent = said(f"sent{self._called}", role="user")
        return ToolReturn(super()._look(ctx), metadata=sent)


_ANSWERS = pytest.mark.parametrize("alike", [True, False], ids=["alike", "different"])


@_ANSWERS
async def test_a_resume_of_an_older_answer_drops_the_other_branch(alike: bool) -> None:
    thread = _Answering(await _user_named("returner"))

    def says(name: str) -> str:
        return "ok" if alike else f"ans {name}"

    await thread.run("r0", "p1", says("r0"))
    await thread.run("r1", "p1", says("r1"))
    await thread.run("r2", "p1", "ans r2", killed=True)
    await thread.run("r3", "p4", source="r2")
    await thread.run("r4", "p4", says("r4"), source="r2", calls=True, killed=True)
    await thread.run("r5", "p6", says("r5"))

    await thread.run("r6", "p7", says("r6"), source="r1")

    assert thread.stored == ["p1", says("r1"), "p7", says("r6")]


@_ANSWERS
async def test_a_resume_of_an_unanswered_run_drops_a_branch_until_it_is_continued(
    alike: bool,
) -> None:
    thread = _Answering(await _user_named("keeper"))
    answers = ["ok"] * 3 if alike else ["one", "two", "three"]
    await thread.run("r0", "p1", answers[0])
    await thread.run("r1", "p2", answers[1], source="r0")
    await thread.run("r2", "p3", source="r0", killed=True)

    await thread.run("r3", "p4", answers[2], source="r2")

    assert thread.stored == ["p1", answers[0], "p3", "p4", answers[2]]

    await thread.run("r4", "p5", "last", source="r1")

    assert thread.stored == ["p1", answers[0], "p2", answers[1], "p5", "last"]


@_ANSWERS
async def test_a_prompt_asked_again_stores_the_answer_of_the_resumed_run(alike: bool) -> None:
    thread = _Answering(await _user_named("retrier"))
    await thread.run("r0", "p1", "first")
    await thread.run("r1", "p2", "ok")
    await thread.run("r2", "p2", "ok" if alike else "again", calls=True, killed=True)

    await thread.run("r3", "p3", "last", source="r2")

    again = ["call c1", "result c1", "ok" if alike else "again"]
    assert thread.stored == ["p1", "first", "p2", *again, "p3", "last"]


async def test_a_tools_message_before_an_answer_does_not_end_the_turn_of_the_run() -> None:
    thread = _Saying(await _user_named("listener"), _sliding(4))
    await thread.turn("p1")
    await thread.turn("p2", source="p1", killed=True)

    # The window has dropped the call of p1 from the history by now, and keeps its answer.
    await thread.turn("p3", source="p2")

    first = thread.row[:5]
    assert [message["role"] for message in first] == [
        "user",
        "assistant",
        "tool",
        "user",
        "assistant",
    ]
    assert first[3]["content"] == "from the tool"


class _Stalling(_Answering):
    """A thread whose model first answers with an empty text, which makes the run ask it again."""

    async def _stream(self, messages: list[ModelMessage], info: Any) -> Any:
        async for delta in super()._stream(messages, info):
            yield delta if len(self.seen) % 2 == 0 else ""


async def test_two_empty_texts_do_not_make_the_answers_of_two_runs_read_the_same() -> None:
    thread = _Stalling(await _user_named("staller"))
    await thread.run("r0", "p1", "first")
    posted = [_user("n", "n"), _user("p1", "p1")]
    thread._answer = "again"
    await thread.turn("r1", source="r0", posted=posted, notes=[])
    asked = "Please return text or call a tool."
    assert thread.stored == ["n", "p1", asked, "again"]

    await thread.turn("r2", source="r0", posted=[_user("p2", "p2")], notes=[])

    assert thread.stored == ["p1", asked, "first", "p2", asked, "again"]
