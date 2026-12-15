from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import ActivityMessage, AssistantMessage, FunctionCall, ToolCall, ToolMessage

from django_ag_ui.agent.is_sent_by_tool import is_sent_by_tool
from django_ag_ui.agent.lend_sent_by_tool import lend_sent_by_tool
from django_ag_ui.constants import SENT_BY_TOOL_FIELD

_MARK = {SENT_BY_TOOL_FIELD: True}


@pytest.mark.parametrize(
    ("metadata", "sent"),
    [
        (_MARK, True),
        ({**_MARK, "card": 1}, True),
        ({SENT_BY_TOOL_FIELD: False}, False),
        ({SENT_BY_TOOL_FIELD: "yes"}, False),
        ({"card": 1}, False),
        (None, False),
    ],
)
def test_only_a_true_mark_counts(metadata: dict[str, Any] | None, sent: bool) -> None:
    assert is_sent_by_tool(AssistantMessage(id="m", content="x", metadata=metadata)) is sent


def test_a_call_and_its_result_never_count() -> None:
    call = ToolCall(id="c", function=FunctionCall(name="f", arguments="{}"))

    assert not is_sent_by_tool(AssistantMessage(id="a", tool_calls=[call], metadata=_MARK))
    assert not is_sent_by_tool(ToolMessage(id="t", tool_call_id="c", content="", metadata=_MARK))


def test_an_activity_never_counts() -> None:
    activity = ActivityMessage(id="a", activity_type="chart", content={}, metadata=_MARK)

    assert not is_sent_by_tool(activity)


def test_a_stored_mark_is_lent_by_id_and_role_beside_what_the_message_has() -> None:
    stored = [AssistantMessage(id="m", content="x", metadata=_MARK), ToolMessage(
        id="plain", tool_call_id="c", content="")]  # fmt: skip
    posted = [
        AssistantMessage(id="m", content="x", metadata={"card": 1}),
        AssistantMessage(id="other", content="x"),
        ToolMessage(id="m", tool_call_id="c", content=""),
    ]

    lent = lend_sent_by_tool(posted, stored)

    assert [message.metadata for message in lent] == [{"card": 1, **_MARK}, None, None]
