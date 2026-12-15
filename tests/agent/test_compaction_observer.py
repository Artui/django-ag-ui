from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import (
    AbstractCapability,
    CompactionModelRequest,
    CompactionRequest,
    CompactionThreshold,
)
from pydantic_ai.exceptions import ModelContextWindowExceededError
from pydantic_ai.messages import (
    CapabilityLoadDeltaPart,
    CompactionPart,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolAvailabilityDeltaPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai_harness.compaction import (
    ClearToolResults,
    SlidingWindowCompaction,
    TieredCompaction,
)

from django_ag_ui.agent.compaction_observer import (
    COMPACTION_SINK,
    Compaction,
    CompactionObserver,
)

# One model, shared by the run context and every request context below. A
# strategy asks whether the request's model is the run's model to find out
# whether some other capability swapped it mid-run; sharing an instance is what
# makes these tests the ordinary "nobody swapped it" case.
_MODEL = TestModel()


def _run_context(messages: list[Any], step: int = 1, run_id: str = "r") -> RunContext[None]:
    """The genuine upstream run context, for the reason the request context is."""
    return RunContext(
        deps=None, model=_MODEL, usage=RunUsage(), messages=messages, run_id=run_id, run_step=step
    )


def _request_context(messages: list[Any]) -> ModelRequestContext:
    """The genuine upstream context rather than a stand-in."""
    return ModelRequestContext(
        model=_MODEL,
        messages=messages,
        model_settings=None,
        model_request_parameters=ModelRequestParameters(),
    )


def _messages(count: int) -> list[Any]:
    """A history of genuine messages, alternating user turn and model reply."""
    return [
        ModelRequest(parts=[UserPromptPart(content=f"user {index}")])
        if index % 2 == 0
        else ModelResponse(parts=[TextPart(content=f"model {index}")])
        for index in range(count)
    ]


def _contexts(count: int) -> tuple[RunContext[None], ModelRequestContext]:
    """A run context and a request context over one history of ``count`` messages."""
    messages = _messages(count)
    return _run_context(messages), _request_context(messages)


def _compaction(
    messages: list[Any], step: int = 1, run_id: str = "r"
) -> tuple[RunContext[None], CompactionRequest]:
    """What core hands a ``compact_history`` hook over ``messages``."""
    conversation = CompactionModelRequest(
        model=_MODEL, settings=None, parameters=ModelRequestParameters()
    )
    request = CompactionRequest(
        reason="threshold", messages=messages, conversation_request=conversation
    )
    return _run_context(messages, step, run_id), request


class _Passthrough(AbstractCapability[Any]):
    """A capability that leaves the history alone."""


class _Trimmer(AbstractCapability[Any]):
    """A host's own capability, which trims before the request rather than in the hook."""

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        request_context.messages = request_context.messages[-3:]
        return request_context


class _Rewriter(AbstractCapability[Any]):
    """A capability that rewrites history without shortening it."""

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        request_context.messages = _messages(len(request_context.messages))
        return request_context


@pytest.fixture
def sink() -> Any:
    recorded: list[Compaction] = []
    token = COMPACTION_SINK.set(recorded)
    yield recorded
    COMPACTION_SINK.reset(token)


def _sizes(sink: list[Compaction]) -> list[tuple[int, int, int]]:
    return [(entry.before, entry.after, entry.removed) for entry in sink]


async def test_records_a_real_compaction_without_counting_its_note(sink: list[Compaction]) -> None:
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    result = await observer.compact_history(*_compaction(_messages(11)))
    # The note, the first user message and the kept tail.
    assert len(result.messages) == 4
    assert result.part.content.startswith("8 earlier messages")
    assert _sizes(sink) == [(11, 3, 8)]


async def test_a_compaction_that_drops_one_message_is_recorded(sink: list[Compaction]) -> None:
    # The note takes the dropped message's place, so the list is as long as it was.
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=3))
    result = await observer.compact_history(*_compaction(_messages(5)))
    assert len(result.messages) == 5
    assert _sizes(sink) == [(5, 4, 1)]


async def test_an_earlier_note_is_not_counted_as_removed(sink: list[Compaction]) -> None:
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    first = await observer.compact_history(*_compaction(_messages(11)))
    grown = [*first.messages, ModelResponse(parts=[TextPart("more")]), _messages(1)[0]]
    sink.clear()
    await observer.compact_history(*_compaction(grown, step=2))
    assert _sizes(sink) == [(5, 3, 2)]


async def test_a_standing_system_prompt_split_from_its_turn_is_not_a_message(
    sink: list[Compaction],
) -> None:
    messages = _messages(11)
    messages[0] = ModelRequest(parts=[SystemPromptPart("Be brief."), *messages[0].parts])
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    await observer.compact_history(*_compaction(messages))
    assert _sizes(sink) == [(11, 3, 8)]


async def test_a_load_recorded_again_by_core_is_not_a_message(sink: list[Compaction]) -> None:
    parts = [CapabilityLoadDeltaPart(loaded=["g"]), ToolAvailabilityDeltaPart(tools_added=["t"])]
    messages = [ModelRequest(parts=parts), *_messages(11)]
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    await observer.compact_history(*_compaction(messages))
    assert _sizes(sink) == [(11, 3, 8)]


async def test_a_declined_compaction_records_nothing(sink: list[Compaction]) -> None:
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=100))
    assert await observer.compact_history(*_compaction(_messages(3))) is None
    assert sink == []


async def test_a_second_attempt_at_one_step_replaces_the_first(sink: list[Compaction]) -> None:
    # Core discards the first attempt's compaction when the model rejects or fails it.
    for keep, step in ((4, 1), (2, 1), (2, 2)):
        observer = CompactionObserver(SlidingWindowCompaction(keep_messages=keep))
        await observer.compact_history(*_compaction(_messages(11), step))
    assert _sizes(sink) == [(11, 3, 8), (11, 3, 8)]


async def test_two_runs_at_one_step_are_two_records(sink: list[Compaction]) -> None:
    for run_id in ("a", "b"):
        observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
        await observer.compact_history(*_compaction(_messages(11), 1, run_id))
    assert _sizes(sink) == [(11, 3, 8), (11, 3, 8)]


async def test_trims_that_carry_no_step_are_each_kept(sink: list[Compaction]) -> None:
    for _ in range(2):
        await CompactionObserver(_Trimmer()).before_model_request(*_contexts(10))
    assert _sizes(sink) == [(10, 3, 7), (10, 3, 7)]


async def test_an_observed_tier_inside_an_observed_strategy_records_once(
    sink: list[Compaction],
) -> None:
    tier = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    observer = CompactionObserver(TieredCompaction(tiers=[tier], target_tokens=1))
    await observer.compact_history(*_compaction(_messages(11)))
    assert _sizes(sink) == [(11, 3, 8)]


async def test_a_trim_before_the_request_is_still_recorded(sink: list[Compaction]) -> None:
    await CompactionObserver(_Trimmer()).before_model_request(*_contexts(10))
    assert _sizes(sink) == [(10, 3, 7)]


async def test_a_trim_and_a_compaction_in_one_step_are_two_records(sink: list[Compaction]) -> None:
    await CompactionObserver(_Trimmer()).before_model_request(*_contexts(10))
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    await observer.compact_history(*_compaction(_messages(11)))
    assert _sizes(sink) == [(10, 3, 7), (11, 3, 8)]


async def test_a_capability_that_does_not_shorten_records_nothing(sink: list[Compaction]) -> None:
    # Only message counts are exposed, so an in-place rewrite is invisible, which is honest here.
    observer = CompactionObserver(_Rewriter())
    await observer.before_model_request(*_contexts(5))
    assert sink == []


async def test_cleared_tool_results_are_compacted_and_record_nothing(
    sink: list[Compaction],
) -> None:
    messages = _messages(1)
    for index in range(4):
        call = ToolCallPart("look", {}, tool_call_id=f"c{index}")
        messages.append(ModelResponse(parts=[call]))
        back = ToolReturnPart("look", "x" * 4000, tool_call_id=f"c{index}")
        messages.append(ModelRequest(parts=[back]))
    observer = CompactionObserver(ClearToolResults(keep_pairs=1))
    result = await observer.compact_history(*_compaction(messages))
    assert result.part.kind == "truncation"
    assert sink == []


async def test_passthrough_capability_records_nothing(sink: list[Compaction]) -> None:
    observer = CompactionObserver(_Passthrough())
    await observer.before_model_request(*_contexts(5))
    assert await observer.compact_history(*_compaction(_messages(5))) is None
    assert sink == []


async def test_without_a_sink_the_observer_is_inert() -> None:
    # Outside this transport there is no stream; recording must not blow up or leak.
    assert COMPACTION_SINK.get() is None
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    result = await observer.compact_history(*_compaction(_messages(10)))
    assert len(result.messages) < 10
    assert COMPACTION_SINK.get() is None


async def test_wrapping_does_not_change_the_compaction_itself(sink: list[Compaction]) -> None:
    messages = _messages(10)
    bare = await SlidingWindowCompaction(keep_messages=2).compact_history(*_compaction(messages))
    observer = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    wrapped = await observer.compact_history(*_compaction(messages))
    assert bare is not None
    assert [m.parts for m in wrapped.messages] == [m.parts for m in bare.messages]


def test_the_wrapped_capability_stays_reachable() -> None:
    # WrapperCapability delegates the rest of the protocol; losing that drops ordering silently.
    inner = SlidingWindowCompaction()
    assert CompactionObserver(inner).wrapped is inner


async def test_a_threshold_for_the_bare_strategy_reaches_it_through_the_observer(
    sink: list[Compaction],
) -> None:
    strategy = SlidingWindowCompaction(keep_messages=2)
    threshold = CompactionThreshold(tokens=1, capability=strategy)
    agent = Agent(_MODEL, capabilities=[threshold, CompactionObserver(strategy)])
    await agent.run("now", message_history=_messages(10))
    assert _sizes(sink) == [(11, 3, 8)]


async def test_an_observed_capability_that_cannot_compact_is_not_asked_to() -> None:
    capabilities = [CompactionThreshold(tokens=1), CompactionObserver(_Passthrough())]
    agent = Agent(_MODEL, capabilities=capabilities)
    with pytest.warns(UserWarning, match="no capability of this run can compact"):
        await agent.run("now", message_history=_messages(10))


async def test_an_overflow_after_a_threshold_compaction_is_one_record(
    sink: list[Compaction],
) -> None:
    calls: list[int] = []

    def model(messages: list[Any], info: Any) -> ModelResponse:
        calls.append(len(messages))
        if len(calls) == 1:
            raise ModelContextWindowExceededError("m", "too long")
        assert any(isinstance(part, CompactionPart) for part in messages[0].parts)
        return ModelResponse(parts=[TextPart("ok")])

    strategy = CompactionObserver(SlidingWindowCompaction(keep_messages=2))
    agent = Agent(FunctionModel(model), capabilities=[CompactionThreshold(tokens=1), strategy])
    await agent.run("now", message_history=_messages(10))
    assert len(calls) == 2
    assert _sizes(sink) == [(11, 3, 8)]
