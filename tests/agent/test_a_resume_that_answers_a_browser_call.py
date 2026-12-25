from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import FunctionToolset, Tool
from pydantic_ai.messages import ModelMessage, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_kept_user_messages_are_stored_once import _PICKED, _KeepingThread
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _contents,
    _frames,
    _row,
    _user,
    _user_named,
)

# The last settled history a step store keeps ends before the call the browser has to answer.
_COMPACTS = pytest.mark.parametrize(
    "options",
    [{"keep_messages": 1000}, {"keep_user_messages": False}, {"keep_user_messages": True}],
    ids=["uncompacted", "summarized", "keeping-prompts"],
)
_VISIBILITY = pytest.mark.parametrize("private", [True, False], ids=["private", "public"])
_POSTS = pytest.mark.parametrize("posts", ["result", "call-and-result", "whole-row"])


async def _asked_to_pick(**options: Any) -> _KeepingThread:
    """A thread whose third turn looked, was sent a note and ended asking the browser to pick."""
    thread = _KeepingThread(await _user_named("picker"), **options)
    await thread.turn("first")
    await thread.turn("second", source="first")
    thread.enqueues, thread.picks = "a note", True
    await thread.turn("third", source="second", calls=1)
    assert bool(thread.summaries) is ("keep_messages" not in options)
    [note, call] = thread.row[-2:]
    assert note["content"]["messages"][0]["content"] == "a note"
    assert [c["id"] for c in call["toolCalls"]] == ["picked"]
    return thread


def _posted(row: list[dict[str, Any]], posts: str) -> list[dict[str, Any]]:
    return [*{"result": [], "call-and-result": row[-1:], "whole-row": row}[posts], _PICKED]


@_POSTS
@_VISIBILITY
@_COMPACTS
@pytest.mark.django_db(transaction=True)
async def test_a_resume_that_answers_a_browser_call_keeps_the_call_and_the_note(
    options: dict[str, Any], private: bool, posts: str
) -> None:
    thread = await _asked_to_pick(private=private, **options)
    before = thread.row

    await thread.post(_posted(before, posts), "fourth", source="third")

    after = thread.row
    assert after[: len(before)] == before
    assert after[len(before)]["toolCallId"] == "picked"
    assert _said(after[len(before) :]) == ["result", "answer 3"]
    _assert_no_id_twice(after)
    told = [
        (type(p), p.tool_call_id)
        for m in thread.seen[-1]
        for p in m.parts
        if isinstance(p, ToolCallPart | ToolReturnPart)
    ]
    assert told[-2:] == [(ToolCallPart, "picked"), (ToolReturnPart, "picked")]
    assert [call_id for _, call_id in told].count("picked") == 2


@_VISIBILITY
@_COMPACTS
@pytest.mark.django_db(transaction=True)
async def test_a_post_of_the_whole_row_stores_the_answer_after_it(
    options: dict[str, Any], private: bool
) -> None:
    thread = await _asked_to_pick(private=private, **options)
    before = thread.row

    await thread.post([*before, _PICKED], "fourth")

    after = thread.row
    assert after[: len(before)] == before
    assert _said(after[len(before) :]) == ["result", "answer 3"]
    _assert_no_id_twice(after)


@_VISIBILITY
@_COMPACTS
@pytest.mark.django_db(transaction=True)
async def test_answering_the_call_again_drops_the_turns_after_it(
    options: dict[str, Any], private: bool
) -> None:
    thread = await _asked_to_pick(private=private, **options)
    before = thread.row
    await thread.post([_PICKED], "fourth", source="third")
    await thread.turn("fifth", source="fourth")

    await thread.post([{**_PICKED, "content": "2"}], "sixth", source="third")

    after = thread.row
    assert after[: len(before)] == before
    assert [after[len(before)][key] for key in ("role", "content")] == ["tool", "2"]
    assert _said(after[len(before) :]) == ["result", "answer 5"]


@_VISIBILITY
@_COMPACTS
@pytest.mark.django_db(transaction=True)
async def test_a_prompt_sent_with_the_answer_and_asked_again_keeps_one_result(
    options: dict[str, Any], private: bool
) -> None:
    thread = await _asked_to_pick(private=private, **options)
    before = thread.row
    posted = [_PICKED, _user("u4", "and this")]
    await thread.post(posted, "fourth", source="third")

    await thread.post(posted, "fifth", source="fourth")

    after = thread.row
    assert after[: len(before)] == before
    assert _said(after[len(before) :]) == ["result", "and this", "answer 4"]
    assert _contents(after, "user")[-1] == "and this"
    _assert_no_id_twice(after)


@_VISIBILITY
@pytest.mark.parametrize("keeps", [True, False])
@pytest.mark.parametrize("keep", [1, 2, 3])
@pytest.mark.django_db(transaction=True)
async def test_a_compacted_thread_answered_twice_drops_only_the_first_answer(
    keep: int, keeps: bool, private: bool
) -> None:
    thread = _KeepingThread(
        await _user_named("picker"), private=private, keep_messages=keep, keep_user_messages=keeps
    )
    await thread.turn("first")
    await thread.turn("second", source="first", calls=2)
    thread.picks = True
    await thread.turn("third", source="second", calls=2)
    before = thread.row
    await thread.post([_PICKED], "fourth", source="third")
    assert _said(thread.row[len(before) :]) == ["result", "answer 3"]

    await thread.post([_PICKED], "fifth", source="third")

    assert thread.row[: len(before)] == before
    assert _said(thread.row[len(before) :]) == ["result", "answer 4"]


def _look() -> str:
    return "ok"


@pytest.mark.django_db(transaction=True)
async def test_a_resume_that_approves_a_call_keeps_it_and_stores_its_result() -> None:
    async def stream(messages: list[ModelMessage], _info: Any) -> Any:
        results = sum(isinstance(p, ToolReturnPart) for m in messages for p in m.parts)
        if results == 2:
            yield "purged"
            return
        name, call_id = ("purge", "c2") if results else ("look", "c1")
        yield {0: DeltaToolCall(name=name, json_args="{}", tool_call_id=call_id)}

    store, user = _ThreadStore(), await _user_named("approver")
    tools = [Tool(_look, name="look"), Tool(_look, name="purge", requires_approval=True)]
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        toolsets=[FunctionToolset(tools)],
    )
    await _drain(await view(_post(_body([_user("u1", "purge it")], run_id="first"))))
    before = _row(store)
    assert _said(before) == ["purge it", "call", "result", "call"]
    approval = {"interruptId": "int-c2", "status": "resolved", "payload": {"approved": True}}
    body = json.dumps({**json.loads(_body([], run_id="second")), "resume": [approval]}).encode()

    frames = _frames(await _drain(await view(_post(body), resume_from="first")))

    assert frames[-1]["type"] == "RUN_FINISHED"
    assert _row(store)[: len(before)] == before
    assert _said(_row(store)[len(before) :]) == ["result", "purged"]
