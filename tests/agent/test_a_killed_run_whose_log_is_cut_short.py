from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import AssistantMessage, FunctionCall, ToolCall
from django_spec_agents.contrib.store.models import StoredRunEvent

from django_ag_ui.agent.without_calls import without_calls
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("keep", [None, 1])
async def test_a_killed_run_keeps_its_notes_where_the_log_of_the_run_before_is_gone(
    keep: int | None,
) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "think send A0")
    await played.run("r1", "r0", "u2", "think send A1 KILLED")
    await StoredRunEvent.objects.filter(log__run_id="r0").adelete()

    await played.run("r2", "r1", "u3", "Done")

    turns = [f"u{at} thought r{at - 1}-c1 =r{at - 1}-c1 +r{at - 1}-c1 A{at - 1}" for at in (1, 2)]
    assert played.told() == " ".join([*turns, "u3 Done"])


async def test_an_edit_sent_to_a_killed_run_whose_log_is_gone_still_stays() -> None:
    played = _Played()
    await played.run("r0", None, "u1 u2", "A0")
    await played.run("r1", "r0", "u2*", "A1 KILLED")
    await played.run("r2", "r1", "u3", "A2 KILLED")
    await StoredRunEvent.objects.filter(log__run_id="r1").adelete()

    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == "u1 u2* A1 u3 A2 u4 Done"


@pytest.mark.parametrize(
    ("logged", "stored"),
    [("Ans", "Answer"), ("Answer", "Answer"), ("", "Answer"), ("Other", "Answer Other")],
    ids=["its-start", "all-of-it", "nothing", "a-later-answer"],
)
async def test_an_answer_whose_end_never_reached_the_log_is_stored_whole_and_once(
    logged: str, stored: str
) -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw Answer KILLED")
    events = StoredRunEvent.objects.filter(log__run_id="r1", event__type="TEXT_MESSAGE_CONTENT")
    async for entry in events:
        if logged:
            entry.event["delta"] = logged
            await entry.asave()
        else:
            await entry.adelete()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == f"u1 A0 u2 r1-c1 =r1-c1 {stored} u3 Done"


async def test_what_the_logged_copy_has_of_a_subagent_or_as_a_bare_id_is_not_stored() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    said = {"role": "assistant", "content": "from a subagent"}
    extra: list[dict[str, Any]] = [{"id": "sub", "subagentRunId": "s1", **said}, {"id": "bare"}]
    async for entry in StoredRunEvent.objects.filter(event__name="ag_ui.thread_before_run"):
        entry.event["value"]["messages"][:0] = extra
        await entry.asave()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"


async def test_a_note_of_another_branch_is_not_stored_in_a_whole_thread_posted_since() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "send A1 KILLED")
    await played.run("r2", "r0", "u5", "send A1 KILLED")
    await played.run("r3", "r1", "ALL u3", "A3 KILLED")

    await played.run("r4", "r3", "u4", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 +r1-c1 A1 u3 A3 u4 Done"


def test_a_message_keeps_the_calls_that_are_not_dropped_and_goes_when_none_is_left() -> None:
    def call(name: str) -> ToolCall:
        return ToolCall(id=name, function=FunctionCall(name="ask", arguments="{}"))

    two = AssistantMessage(id="two", tool_calls=[call("a"), call("b")])
    said = AssistantMessage(id="said", content="Let me ask.", tool_calls=[call("a")])
    alone = AssistantMessage(id="alone", tool_calls=[call("a")])

    left = without_calls([two, said, alone], {"a"})

    assert left == [
        two.model_copy(update={"tool_calls": [call("b")]}),
        said.model_copy(update={"tool_calls": None}),
    ]
