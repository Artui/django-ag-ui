from __future__ import annotations

import json
from typing import Any

import pytest
from ag_ui.core import (
    ActivityMessage,
    ActivitySnapshotEvent,
    AssistantMessage,
    Message,
    ReasoningMessage,
    UserMessage,
)
from django.http import StreamingHttpResponse
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.conversation import Conversation
from pydantic_ai.messages import ToolReturn
from pydantic_ai.models.function import AgentInfo, DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui import AGUIServer, ToolRegistry
from django_ag_ui.agent.with_stored_activities import with_stored_activities
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_a_run_logs_the_thread_it_began_on import _opening, _posted, _replayed
from tests.agent.test_events_view import _events, _server
from tests.agent.test_replay_head import _Client
from tests.authed_request_factory import AuthedRequestFactory
from tests.stored_messages import load_messages

CHART: dict[str, Any] = {"id": "x1", "role": "activity", "activityType": "chart", "content": {}}


async def _turn(messages: list[dict[str, Any]], seen: list[list[Any]]) -> list[dict[str, Any]]:
    async def stream_fn(history: list, info: AgentInfo) -> Any:
        seen.append(history)
        yield "done"

    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(stream_function=stream_fn),
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        config=build_ag_ui_config(heartbeat_seconds=0),
    )
    view = next(p for p in server.urls[0] if p.name == "endpoint").callback
    body = {
        "threadId": "t-a",
        "runId": "r-a",
        "state": {},
        "messages": messages,
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }
    request = AuthedRequestFactory().post(
        "/agent/", data=json.dumps(body), content_type="application/json"
    )
    response = await view(request)
    assert isinstance(response, StreamingHttpResponse)
    [_ async for _ in response.streaming_content]
    return (await DefaultConversationStore().load("t-a", request=request)).messages


@pytest.mark.django_db(transaction=True)
async def test_an_activity_the_client_left_out_is_still_stored_after_the_next_turn() -> None:
    first = [
        {"id": "u1", "role": "user", "content": "hi"},
        {"id": "a1", "role": "assistant", "content": "A"},
        CHART,
        {"id": "a2", "role": "assistant", "content": "B"},
    ]
    await DefaultConversationStore().save(
        Conversation("t-a", messages=first, owner_id="1"), request=AuthedRequestFactory().get("/")
    )
    posted = [m for m in first if m["role"] != "activity"]
    seen: list[list[Any]] = []

    stored = await _turn([*posted, {"id": "u2", "role": "user", "content": "more"}], seen)

    assert [m["id"] for m in stored[:5]] == ["u1", "a1", "x1", "a2", "u2"]
    assert stored[2] == CHART
    assert "chart" not in str(seen[0])


def _user(message_id: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content=message_id)


def _said(message_id: str) -> AssistantMessage:
    return AssistantMessage(id=message_id, role="assistant", content=message_id)


def _activity(message_id: str) -> ActivityMessage:
    return ActivityMessage(id=message_id, role="activity", activity_type="chart", content={})


def _ids(messages: list[Message]) -> list[str]:
    return [message.id for message in messages]


STORED = [_user("u1"), _activity("x0"), _said("a1"), _activity("x1"), _user("u2"), _said("b1")]
STORED += [_activity("x2")]


def test_a_new_turn_keeps_every_stored_activity_in_its_place() -> None:
    posted = [_user("u1"), _said("a1"), _user("u2"), _said("b1"), _user("u3")]

    assert _ids(with_stored_activities(posted, STORED)) == [
        "u1",
        "x0",
        "a1",
        "x1",
        "u2",
        "b1",
        "x2",
        "u3",
    ]


def test_an_edited_prompt_keeps_the_activities_of_the_turns_before_it() -> None:
    posted = [_user("u1"), _said("a1"), _user("u2-edited")]

    assert _ids(with_stored_activities(posted, STORED)) == ["u1", "x0", "a1", "x1", "u2-edited"]


def test_a_resubmitted_prompt_drops_the_activities_of_the_run_it_replaces() -> None:
    posted = [_user("u1"), _said("a1"), _user("u2")]

    assert _ids(with_stored_activities(posted, STORED)) == ["u1", "x0", "a1", "x1", "u2"]
    assert _ids(with_stored_activities([_user("u1")], STORED)) == ["u1"]


def test_a_client_that_posts_activities_keeps_its_own_list() -> None:
    posted = [_user("u1"), _said("a1"), _user("u2"), _said("b1"), _activity("x2")]

    assert with_stored_activities(posted, STORED) == posted


def test_a_thread_that_disagrees_from_the_start_keeps_none() -> None:
    posted = [_user("other"), _user("next")]

    assert with_stored_activities(posted, STORED) == posted
    assert with_stored_activities(posted, []) == posted


def test_the_posted_copy_of_an_agreed_turn_is_the_one_kept() -> None:
    posted = [UserMessage(id="u1", role="user", content="as posted"), _user("u9")]

    assert with_stored_activities(posted, STORED)[0] is posted[0]


def _thought(message_id: str) -> ReasoningMessage:
    return ReasoningMessage(id=message_id, role="reasoning", content=message_id)


def test_a_thought_the_row_lacks_ends_no_agreement_and_stays_with_its_message() -> None:
    posted = [_user("u1"), _thought("g1"), _said("a1"), _user("u2"), _thought("g2"), _thought("g3")]
    posted += [_said("b1"), _thought("g4"), _user("u3")]

    assert _ids(with_stored_activities(posted, STORED)) == [
        *("u1", "x0", "g1", "a1", "x1", "u2", "g2", "g3", "b1", "x2", "g4", "u3")
    ]


def test_a_thought_the_row_lacks_does_not_hide_a_turn_that_disagrees() -> None:
    posted = [_user("u1"), _thought("g1"), _said("a9"), _user("u2")]

    assert _ids(with_stored_activities(posted, STORED)) == ["u1", "g1", "a9", "u2"]


def test_a_thought_the_row_holds_agrees_as_any_message_does() -> None:
    stored = [_user("u1"), _thought("g1"), _said("a1"), _activity("x1"), _said("a2")]
    posted = [_user("u1"), _thought("g1"), _said("a1"), _said("a2"), _user("u2")]

    assert _ids(with_stored_activities(posted, stored)) == ["u1", "g1", "a1", "x1", "a2", "u2"]


def test_an_answer_the_row_lacks_ends_the_agreement() -> None:
    posted = [_user("u1"), _said("new"), _said("a1"), _user("u2"), _said("b1"), _user("u3")]

    assert with_stored_activities(posted, STORED) == posted


def test_a_stored_thought_out_of_its_place_still_ends_the_agreement() -> None:
    stored = [_user("u1"), _thought("g1"), _said("a1"), _activity("x1"), _said("a2")]
    posted = [_user("u1"), _said("a1"), _thought("g1"), _said("a2")]

    assert _ids(with_stored_activities(posted, stored)) == ["u1", "a1", "g1", "a2"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("step_store", [None, DefaultStepStore], ids=["row", "steps"])
async def test_a_view_of_a_failed_run_that_thought_outlives_the_next_turn(step_store: Any) -> None:
    def draw() -> ToolReturn:
        content = {"html": "drawn"}
        drawn = ActivitySnapshotEvent(message_id="x9", activity_type="mcp-apps", content=content)
        return ToolReturn(return_value="drew it", metadata=[drawn])

    async def stream(history: list[Any], info: AgentInfo) -> Any:
        if len(history) == 1:
            yield {0: DeltaThinkingPart(content="hm")}
            yield {1: DeltaToolCall(name="draw", json_args="{}", tool_call_id="k1")}
        elif "go on" not in str(history):
            raise RuntimeError("the provider went away")
        else:
            yield "done"

    server = _server(
        FunctionModel(stream_function=stream),
        DefaultRunStore(),
        toolsets=[FunctionToolset([draw])],
        step_store=step_store,
    )
    asked = {"id": "u1", "role": "user", "content": "draw it"}
    first = _Client([asked])
    for event in _events(await _posted(server, [asked], "r1")):
        first.add(event)
    row = [m["role"] for m in await load_messages("t1")]
    posted = [m for m in first.messages if m["role"] != "activity"]
    more = {"id": "u2", "role": "user", "content": "go on"}
    await _posted(server, [*posted, more], "r2")

    replay = await _replayed(server)

    assert [m["role"] for m in first.messages] == [
        *("user", "reasoning", "assistant", "tool", "activity")
    ]
    assert sorted(row) == ["activity", "assistant", "tool", "user"]
    assert _opening(replay) == [*first.messages, more]
    assert "x9" in [m["id"] for m in await load_messages("t1")]


def test_an_answer_the_post_lacks_ends_the_agreement() -> None:
    left_out, view, last = _said("a1"), _activity("x1"), _said("a2")
    posted = [_user("u1"), last, _user("u2")]

    assert with_stored_activities(posted, [_user("u1"), left_out, view, last]) == posted
