from __future__ import annotations

from ag_ui.core import AssistantMessage, FunctionCall, Message, ToolCall, ToolMessage, UserMessage

from django_ag_ui.agent.is_unbranched import is_unbranched
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def _failed_after_a_call(*queued: Message) -> list[Message]:
    call = ToolCall(id="c1", function=FunctionCall(name="send", arguments="{}"))
    return [
        UserMessage(id="u1", content="one"),
        AssistantMessage(id="a1", tool_calls=[call]),
        ToolMessage(id="t1", tool_call_id="c1", content="sent"),
        *queued,
    ]


def test_a_prompt_the_run_never_read_is_another_branchs_where_it_follows_a_tools_result() -> None:
    run = _failed_after_a_call()
    listed = [ThreadPrompt.of(run[0])]
    turn = [UserMessage(id="u2", content="two"), AssistantMessage(id="a2", content="A2")]

    assert not is_unbranched([*run, *turn], listed, run, whole=True)


def test_a_message_the_run_read_after_a_tools_result_is_its_own() -> None:
    run = _failed_after_a_call(UserMessage(id="q1", content="queued"))

    assert is_unbranched(run, [ThreadPrompt.of(run[0])], run, whole=True)


def test_a_prompt_of_another_branch_at_the_end_is_not_the_compacted_runs() -> None:
    run = [UserMessage(id="u1", content="one"), AssistantMessage(id="a1", content="A1")]
    thread = [*run, UserMessage(id="u2", content="two")]

    assert not is_unbranched(thread, [ThreadPrompt.of(run[0])], run, whole=False)


def test_an_answer_the_compacted_run_does_not_hold_is_another_branchs() -> None:
    asked = UserMessage(id="u1", content="one")
    run = [asked, AssistantMessage(id="a1", content="A1")]
    thread = [asked, AssistantMessage(id="a2", content="A2")]

    assert is_unbranched(run, [ThreadPrompt.of(asked)], run, whole=False)
    assert not is_unbranched(thread, [ThreadPrompt.of(asked)], run, whole=False)
