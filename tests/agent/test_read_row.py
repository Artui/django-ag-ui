from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import ActivityMessage, AssistantMessage, Message, UserMessage
from django_spec_agents.persistence.types.conversation import Conversation
from pydantic import ValidationError

from django_ag_ui import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.agent.read_row import read_row
from django_ag_ui.agent.with_stored_activities import with_stored_activities
from django_ag_ui.agent.without_lone_answers import without_lone_answers
from django_ag_ui.constants import NAMED_BY_SERVER_FIELD, SAVED_RUN_ACTIVITY_TYPE


def _user(message_id: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content=message_id)


def _named(message_id: str, mark: Any = True) -> AssistantMessage:
    metadata = {NAMED_BY_SERVER_FIELD: mark}
    return AssistantMessage(id=message_id, role="assistant", content="x", metadata=metadata)


def _ids(messages: list[Message]) -> list[str]:
    return [message.id for message in messages]


def test_a_client_that_posts_its_views_keeps_them_and_the_message() -> None:
    chart = ActivityMessage(id="x1", role="activity", activity_type="chart", content={})
    other = chart.model_copy(update={"id": "x2"})
    stored = [_user("u1"), other, _named("t1-1")]

    kept = with_stored_activities([_user("u1"), chart, _user("u2")], stored)

    assert _ids(kept) == ["u1", "t1-1", "x1", "u2"]


@pytest.mark.parametrize("mark", [None, False, "yes"])
def test_only_a_true_mark_keeps_a_message_the_client_lacks(mark: Any) -> None:
    stored = [_user("u1"), _named("a1", mark)]

    assert _ids(with_stored_activities([_user("u1"), _user("u2")], stored)) == ["u1", "u2"]
    assert without_lone_answers([_named("a1", mark), _user("u1")], []) == [_user("u1")]


def test_the_servers_records_take_no_place_and_a_named_message_is_not_marked() -> None:
    record = {"id": "s", "role": "activity", "content": {}}
    kinds = (SAVED_RUN_ACTIVITY_TYPE, GUIDES_OFFERED_EVENT_NAME)
    records = [record | {"id": kind, "activityType": kind} for kind in kinds]
    theirs = {"id": "t1-1", "role": "assistant", "content": "x", "metadata": {"card": 1}}
    added = {"role": "assistant", "content": "added", "metadata": {"card": 2}}

    row = read_row(
        Conversation(
            "t1", messages=[*records, {"id": "u1", "role": "user", "content": "hi"}, added, theirs]
        )
    )

    assert _ids(row) == [*kinds, "u1", "t1-1-", "t1-1"]
    assert [m.metadata for m in row[-2:]] == [{"card": 2, NAMED_BY_SERVER_FIELD: True}, {"card": 1}]


def test_a_row_that_holds_no_message_is_refused_as_unreadable() -> None:
    with pytest.raises(ValidationError):
        read_row(Conversation("t1", messages=["no message"]))
