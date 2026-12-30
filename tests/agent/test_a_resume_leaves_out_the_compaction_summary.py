from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter
from pydantic_ai_harness.compaction import (
    CompactOnRequest,
    SlidingWindowCompaction,
    SummarizingCompaction,
)

from django_ag_ui import CompactionObserver
from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.persistence.utils import messages_to_jsonable
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import (
    _body,
    _CompactingModel,
    _compactions,
    _contents,
    _frames,
    _prompts,
    _row,
    _user,
    _user_named,
    _view,
)

_STEERING = "operator-only steering"
_MODES = pytest.mark.parametrize("mode", ["server", "client"])


def _repeats_the_steering(messages: list[ModelMessage], info: Any) -> ModelResponse:
    assert _STEERING in str(messages)
    return ModelResponse(parts=[TextPart(f"SUMMARY {_STEERING}")])


def _summarizing() -> AbstractCapability[Any]:
    return SummarizingCompaction(model=FunctionModel(_repeats_the_steering), keep_messages=2)


def _sliding() -> AbstractCapability[Any]:
    return SlidingWindowCompaction(keep_messages=2)


def steers(ctx: RunContext[Any]) -> str:
    ctx.enqueue(ModelRequest(parts=[SystemPromptPart(_STEERING)]))
    return "ok"


async def _steered_then_compacted(messages: list[ModelMessage], info: Any) -> Any:
    """Calls the steering tool, asks for a compaction, then answers every later turn."""
    returned = [
        part.tool_name
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    if returned:
        done = returned[-1] == "compact_context"
        name = None if done else "compact_context"
    else:
        name = "steers" if _prompts(messages) == ["go"] else None
    if name is None:
        yield "done"
    else:
        yield {0: DeltaToolCall(name=name, json_args="{}", tool_call_id=name)}


def _summaries(messages: list[ModelMessage]) -> list[str | None]:
    return [
        part.content
        for message in messages
        for part in message.parts
        if isinstance(part, CompactionPart)
    ]


def _activities(row: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [message for message in row if message["role"] == "activity"]


async def _compacted_thread(
    mode: str, strategy: Callable[[], AbstractCapability[Any]] = _summarizing
) -> tuple[DjangoAGUIView, _ThreadStore, list[list[ModelMessage]]]:
    """A view whose run ``r1`` compacted its first steps, with what its model was sent."""
    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: Any) -> Any:
        seen.append(list(messages))
        async for chunk in _steered_then_compacted(messages, info):
            yield chunk

    store = _ThreadStore()
    user = await _user_named("resumer-of-a-compacted-run")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        toolsets=[FunctionToolset([steers])],
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        capabilities=[CompactionObserver(strategy()), CompactOnRequest()],
        config=build_ag_ui_config(manage_system_prompt=mode),
    )
    await _send(view, _body([_user("u1", "go")], run_id="r1"))
    assert len(_summaries(seen[-1])) == 1
    seen.clear()
    return view, store, seen


async def _send(view: DjangoAGUIView, body: bytes, **kwargs: Any) -> None:
    frames = _frames(await _drain(await view(_post(body), **kwargs)))
    assert [frame for frame in frames if frame["type"] == "RUN_ERROR"] == []


async def _resume(view: DjangoAGUIView, resumed: str, *, run_id: str, prompt: str) -> None:
    await _send(view, _body([_user(run_id, prompt)], run_id=run_id), resume_from=resumed)


_STRATEGIES = pytest.mark.parametrize("strategy", [_summarizing, _sliding])


@_MODES
@_STRATEGIES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_without_its_row_gives_the_model_the_compaction_and_stores_none(
    mode: str, strategy: Callable[[], AbstractCapability[Any]]
) -> None:
    view, store, seen = await _compacted_thread(mode, strategy)
    store.rows.clear()

    await _resume(view, "r1", run_id="r2", prompt="and now?")

    (summary,) = _summaries(seen[0])
    assert summary
    assert (_STEERING in summary) is (strategy is _summarizing)
    assert _activities(_row(store)) == []
    assert _STEERING not in json.dumps(_row(store))
    assert _contents(_row(store), "user")[-1:] == ["and now?"]

    await _resume(view, "r2", run_id="r3", prompt="and then?")

    assert _summaries(seen[1]) == [summary]
    assert _activities(_row(store)) == []
    assert _contents(_row(store), "user")[-2:] == ["and now?", "and then?"]


@_MODES
@pytest.mark.django_db(transaction=True)
async def test_a_resume_with_its_row_adds_the_new_turn_to_the_whole_transcript(mode: str) -> None:
    view, store, seen = await _compacted_thread(mode)
    before = _row(store)

    await _resume(view, "r1", run_id="r2", prompt="and now?")

    assert len(_summaries(seen[0])) == 1
    after = _row(store)
    assert after[: len(before)] == before
    assert [m["content"] for m in after[len(before) :]] == ["and now?", "done"]
    assert "SUMMARY" not in json.dumps(after)


@pytest.mark.django_db(transaction=True)
async def test_a_row_that_already_holds_a_summary_keeps_it_on_a_resume() -> None:
    view, store, seen = await _compacted_thread("server")
    earlier = ModelRequest(parts=[CompactionPart(content="saved before")])
    store.rows["t1"].messages[:0] = messages_to_jsonable(AGUIAdapter.dump_messages([earlier]))
    before = list(_row(store))

    await _resume(view, "r1", run_id="r2", prompt="and now?")

    assert _row(store)[: len(before)] == before
    assert [content for _, content in _compactions(_row(store))] == ["saved before"]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_whose_row_shares_no_message_with_it_stores_no_summary() -> None:
    view, store, seen = await _compacted_thread("server")
    store.rows["t1"].messages[:] = [_user("other", "something else")]

    await _resume(view, "r1", run_id="r2", prompt="and now?")

    assert len(_summaries(seen[0])) == 1
    assert _activities(_row(store)) == []
    assert _STEERING not in json.dumps(_row(store))

    await _send(view, _body([*_row(store), _user("u3", "third")], run_id="r3"))

    assert _summaries(seen[1]) == []
    # The row is kept: it could as well hold the turns the summary replaced.
    assert _prompts(seen[1]) == ["something else", "and now?", "third"]


@pytest.mark.django_db(transaction=True)
async def test_the_next_ordinary_turn_has_the_kept_messages_and_not_the_summarized_turns() -> None:
    view, store, seen = await _compacted_thread("server")
    store.rows.clear()
    await _resume(view, "r1", run_id="r2", prompt="and now?")
    seen.clear()

    await _send(view, _body([*_row(store), _user("u3", "third")], run_id="r3"))
    await _resume(view, "r3", run_id="r4", prompt="fourth")
    await _resume(view, "r2", run_id="r5", prompt="fifth")

    ordinary, resumed, from_the_snapshot = seen
    assert _summaries(ordinary) == _summaries(resumed) == []
    assert _prompts(ordinary) == ["and now?", "third"]
    # The history opens with the kept call, which its result follows.
    call, result = ordinary[:2]
    assert [part.part_kind for part in call.parts] == ["tool-call"]
    assert [part.part_kind for part in result.parts] == ["tool-return"]
    assert len(_summaries(from_the_snapshot)) == 1


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_that_shares_a_request_with_a_summary_is_still_stored() -> None:
    view, store, seen = await _compacted_thread("server")
    earlier = ModelRequest(parts=[CompactionPart(content="posted summary")])
    posted = messages_to_jsonable(AGUIAdapter.dump_messages([earlier]))
    await _send(view, _body([*posted, _user("p1", "hello")], run_id="p1", thread_id="t2"))
    assert [part.part_kind for part in seen[0][0].parts] == ["compaction", "user-prompt"]
    store.rows.clear()

    body = _body([_user("p2", "again")], run_id="p2", thread_id="t2")
    await _send(view, body, resume_from="p1")

    assert _summaries(seen[1]) == ["posted summary"]
    assert _activities(_row(store, "t2")) == []
    assert _contents(_row(store, "t2"), "user") == ["hello", "again"]


@pytest.mark.django_db(transaction=True)
async def test_a_compaction_the_provider_streamed_is_still_stored_without_its_row() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("provider-compacted"), store, _CompactingModel("openai"))
    await _send(view, _body([_user("u1", "hello")], run_id="r1"))
    store.rows.clear()

    await _resume(view, "r1", run_id="r2", prompt="again")

    assert [content for _, content in _compactions(_row(store))] == ["summary 1", "summary 2"]
