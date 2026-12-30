from __future__ import annotations

from ag_ui.core import AssistantMessage, FunctionCall, ToolCall

from django_ag_ui.agent.without_calls import without_calls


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
