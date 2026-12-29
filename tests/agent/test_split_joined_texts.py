from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from ag_ui.core import AssistantMessage
from pydantic_ai import Agent, BinaryContent
from pydantic_ai.messages import (
    FilePart,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.message_model_id import MODEL_ID_FIELD
from django_ag_ui.agent.split_joined_texts import split_joined_texts
from tests.agent.test_agui_view import _drain, _post, _ThreadStore
from tests.agent.test_citations_are_carried import _whole_parts  # noqa: F401
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _contents,
    _row,
    _user,
    _user_named,
    _view,
)
from tests.agent.test_stored_ids_match_the_stream import (
    _after_a_tool_return,
    _assert_unique,
    _ids,
    _new,
    _run,
    _session,
    _Store,
)

FILE = FilePart(content=BinaryContent(data=b"png", media_type="image/png"))
_ASKED, _MORE = _user("u1", "draw"), _user("u2", "more?")


def _agent(*first: Any) -> Agent[None, Any]:
    async def stream_fn(messages: list, info: Any) -> Any:
        if _after_a_tool_return(messages):
            yield TextPart(content="done")
            return
        for item in first:
            yield item

    agent: Agent[None, Any] = Agent(FunctionModel(stream_function=stream_fn))

    @agent.tool_plain
    def lookup() -> str:
        return "ok"

    return agent


def _texts(stored: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    return [(m["id"], m.get("content")) for m in stored if m["role"] == "assistant"]


def _assistant(message_id: str, content: str) -> AssistantMessage:
    return AssistantMessage(id=message_id, role="assistant", content=content)


async def test_each_piece_of_a_file_split_answer_is_stored_under_its_streamed_id() -> None:
    store = _Store()

    frames = await _run(_session(_agent(TextPart(content="B"), FILE, TextPart(content="C")), store))

    _, finished = store.saved
    stored = _new(finished, after=1)
    assert _texts(stored) == list(zip(_ids(frames, "TEXT_MESSAGE_START"), ["B", "C"], strict=True))
    assert all(MODEL_ID_FIELD in m["metadata"] for m in stored)
    _assert_unique(finished)


async def test_a_call_after_a_file_split_rides_on_the_piece_it_streamed_under() -> None:
    store = _Store()
    call = {2: DeltaToolCall(name="lookup", json_args="{}", tool_call_id="c1")}

    frames = await _run(
        _session(_agent(TextPart(content="B"), FILE, TextPart(content="C"), call), store)
    )

    b_id, c_id, done_id = _ids(frames, "TEXT_MESSAGE_START")
    (parent,) = {f["parentMessageId"] for f in frames if f["type"] == "TOOL_CALL_START"}
    _, finished = store.saved
    first, calling, result, done = _new(finished, after=1)
    assert (first["id"], first["content"]) == (b_id, "B")
    assert (calling["id"], calling["content"], parent) == (c_id, "C", c_id)
    assert [c["id"] for c in calling["toolCalls"]] == ["c1"]
    assert (result["toolCallId"], done["id"], done["content"]) == ("c1", done_id, "done")


async def test_a_posted_back_split_answer_keeps_both_pieces_in_the_next_save() -> None:
    store = _Store()
    await _run(_session(_agent(TextPart(content="B"), FILE, TextPart(content="C")), store))
    _, first = store.saved

    await _run(
        _session(
            _agent(TextPart(content="again")),
            store,
            messages=[*first.messages, {"id": "u2", "role": "user", "content": "more?"}],
        )
    )

    *_, second = store.saved
    assert second.messages[: len(first.messages)] == first.messages


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("joined", [False, True], ids=["in-pieces", "joined-by-an-older-release"])
async def test_a_resumed_run_keeps_a_file_split_answer_as_the_row_holds_it(joined: bool) -> None:
    store, user = _ThreadStore(), await _user_named("splitter")
    first = _agent(TextPart(content="B"), FILE, TextPart(content="C"))
    await _drain(await _view(user, store, first.model)(_post(_body([_ASKED], run_id="r1"))))
    again = _view(user, store, _agent(TextPart(content="again")).model)
    await _drain(await again(_post(_body([_MORE], run_id="r2")), resume_from="r1"))
    if joined:
        # An older release stored the two pieces as one message.
        answer = {"id": "X", "role": "assistant", "content": "B\nC"}
        asked, _, _, *rest = _row(store)
        store.rows["t1"] = replace(store.rows["t1"], messages=[asked, answer, *rest])
    held = _row(store)

    third = _body([_user("u3", "and now?")], run_id="r3")
    await _drain(await again(_post(third), resume_from="r2"))

    row = _row(store)
    assert row[: len(held)] == held
    assert _contents(held, "assistant") == [*(["B\nC"] if joined else ["B", "C"]), "again"]
    assert _contents(row, "assistant") == [*_contents(held, "assistant"), "again"]
    _assert_no_id_twice(row)


def test_adjacent_texts_and_a_newline_inside_one_stay_one_message() -> None:
    response = ModelResponse(parts=[TextPart(content="B\n"), TextPart(content="C"), FILE])
    dumped = AGUIAdapter._dump_response_parts(response)

    assert split_joined_texts(response, dumped) == dumped


def test_a_text_that_starts_with_a_newline_after_a_file_is_cut_after_the_join() -> None:
    response = ModelResponse(parts=[TextPart(content="B"), FILE, TextPart(content="\nC")])

    (first, second) = split_joined_texts(response, AGUIAdapter._dump_response_parts(response))

    assert (first.content, second.content) == ("B", "\nC")


def test_three_pieces_split_where_each_streamed() -> None:
    parts = [TextPart(content="A"), FILE, TextPart(content="B"), FILE, TextPart(content="C")]
    response = ModelResponse(parts=parts)
    dumped = AGUIAdapter._dump_response_parts(response)

    split = split_joined_texts(response, dumped)

    assert [m.content for m in split] == ["A", "B", "C"]
    assert split[-1].id == dumped[-1].id
    assert len({m.id for m in split}) == 3


def test_reasoning_before_the_texts_is_passed_over() -> None:
    parts = [ThinkingPart(content="hm"), TextPart(content="B"), FILE, TextPart(content="C")]
    response = ModelResponse(parts=parts)

    split = split_joined_texts(response, AGUIAdapter._dump_response_parts(response))

    assert [(m.role, m.content) for m in split] == [
        ("reasoning", "hm"),
        ("assistant", "B"),
        ("assistant", "C"),
    ]


def test_a_dump_the_parts_do_not_spell_is_left_whole() -> None:
    response = ModelResponse(parts=[TextPart(content="B"), FILE, TextPart(content="C")])
    dumped: list[Any] = [_assistant("m", "B\nC and more")]

    assert split_joined_texts(response, dumped) == dumped


def _split(*parts: Any) -> list[str | None]:
    response = ModelResponse(parts=list(parts))
    split = split_joined_texts(response, AGUIAdapter._dump_response_parts(response))
    return [getattr(message, "content", None) for message in split]


def test_the_same_text_on_both_sides_of_a_file_splits() -> None:
    assert _split(TextPart(content="A"), FILE, TextPart(content="A")) == ["A", "A"]


def test_an_empty_text_after_a_file_splits_off_empty() -> None:
    assert _split(TextPart(content="A"), FILE, TextPart(content="")) == ["A", ""]


def test_text_after_a_call_starts_its_own_message_and_splits_no_further() -> None:
    call = ToolCallPart(tool_name="lookup", args={}, tool_call_id="c1")
    parts = (TextPart(content="A"), FILE, TextPart(content="B"), call, TextPart(content="C"))

    assert _split(*parts) == ["A", "B", "C"]
