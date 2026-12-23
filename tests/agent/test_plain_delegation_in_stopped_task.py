from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import DeltaToolCall
from pydantic_ai_harness.sub_agents import SubAgent, SubAgents, TaskControl

from django_ag_ui import SubAgentObserver
from tests.agent.test_subagent_stop import _by_force, _by_stop, _Child, _delegations, _Run
from tests.agent.test_subagent_task_control import _call
from tests.agent.test_task_controls_view import _model, _said

_CANCELLED = ("SUBAGENT_ERROR", "cancelled")
_FAILED = ("SUBAGENT_ERROR", None)
_FINISHED = ("SUBAGENT_FINISHED", None)


def _over(
    inner: _Child, name: str = "researcher", beneath: Sequence[Any] = (), **options: Any
) -> _Child:
    """A sub-agent that hands its work to ``inner`` through a plain delegation of its own."""
    plain = SubAgents(agents=[SubAgent(inner.agent)], agent_folders=None, max_depth=5, **options)
    outer = _Child(name, capabilities=[SubAgentObserver(plain), *beneath])
    args = {"agent_name": inner.name, "task": "Go."}
    outer.agent.model = _model(
        _said(_call("delegate_task", args, f"call-{inner.name}")), _said("Heard back.")
    )
    return outer


def _closed(events: list[dict[str, Any]]) -> dict[str, tuple[str, str | None]]:
    """How each delegation closed, by its call id: the event type and code."""
    return {
        event["subagentRunId"].removeprefix("subagent-"): (event["type"], event.get("code"))
        for event in events
        if event["type"] in ("SUBAGENT_FINISHED", "SUBAGENT_ERROR")
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("background", [False, True], ids=["foreground", "background"])
@pytest.mark.parametrize("stop", [_by_stop, _by_force], ids=["stop", "force"])
async def test_a_plain_delegation_in_a_stopped_task_closes_cancelled(
    stop: Callable[[_Run, _Child], Any], background: bool
) -> None:
    digger = _Child("digger")
    delegate = _delegations("researcher", background=background)
    run = _Run(_over(digger), delegate=delegate, control=TaskControl())
    await run.start(digger)

    assert await stop(run, digger) == 202

    assert _closed(await run.events()) == {"call-1": _CANCELLED, "call-digger": _CANCELLED}


@pytest.mark.django_db(transaction=True)
async def test_every_plain_level_inside_a_stopped_task_closes_cancelled() -> None:
    digger = _Child("digger")
    run = _Run(_over(_over(digger, "reader")), control=TaskControl())
    await run.start(digger)

    await run.stop()

    assert _closed(await run.events()) == {
        "call-1": _CANCELLED,
        "call-reader": _CANCELLED,
        "call-digger": _CANCELLED,
    }


@pytest.mark.django_db(transaction=True)
async def test_a_plain_delegation_that_is_refused_inside_a_task_closes_failed() -> None:
    digger = _Child("digger")
    reader = _over(digger)
    refused = {"agent_name": "nobody", "task": "Go."}
    reader.agent.model = _model(
        _said(_call("delegate_task", refused, "call-nobody")), _said("Heard back.")
    )
    run = _Run(reader, control=TaskControl())
    await run.start()

    assert _closed(await run.events())["call-nobody"] == _FAILED


class _Breaks(AbstractCapability[Any]):
    """Answers the cancellation of a delegate call with a failure of its own."""

    async def wrap_tool_execute(
        self, ctx: Any, *, call: Any, tool_def: Any, args: Any, handler: Any
    ) -> Any:
        try:
            return await handler(args)
        except asyncio.CancelledError:
            raise ValueError("the spade broke") from None


@pytest.mark.django_db(transaction=True)
async def test_a_plain_delegation_that_fails_while_its_task_is_stopped_closes_failed() -> None:
    digger = _Child("digger")
    run = _Run(_over(digger, beneath=[_Breaks()]), control=TaskControl())
    await run.start(digger)

    await run.stop()

    assert _closed(await run.events())["call-digger"] == _FAILED


@pytest.mark.django_db(transaction=True)
async def test_a_task_the_model_cancelled_is_no_persons_stop_for_what_is_inside_it() -> None:
    async def cancel(messages: list[ModelMessage]) -> Any:
        await digger.entered.wait()
        return _call("cancel_task", {"task_id": await run.task_id(), "force": True}, "call-2")

    digger = _Child("digger")
    delegate = _delegations("researcher", background=True)
    run = _Run(_over(digger), delegate=delegate, control=TaskControl(), then=(cancel,))
    await run.start(digger)

    assert _closed(await run.events()) == {"call-1": _CANCELLED, "call-digger": _FAILED}


def _crashing(name: str, error: type[BaseException] = ValueError) -> _Child:
    """A sub-agent whose model raises on its first request."""

    async def crash(messages: list[ModelMessage]) -> Any:
        raise error("no spade")

    child = _Child(name)
    child.agent.model = _model(crash)
    return child


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("background", [False, True], ids=["foreground", "background"])
async def test_a_plain_delegation_that_crashes_inside_a_task_closes_failed(
    background: bool,
) -> None:
    delegate = _delegations("researcher", background=background)
    run = _Run(_over(_crashing("digger")), delegate=delegate, control=TaskControl())
    await run.start()

    assert _closed(await run.events()) == {"call-1": _FINISHED, "call-digger": _FAILED}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("background", [False, True], ids=["foreground", "background"])
async def test_a_plain_delegation_whose_crash_is_contained_inside_a_task_closes_failed(
    background: bool,
) -> None:
    reader = _over(_crashing("digger"), contain_errors=True)
    delegate = _delegations("researcher", background=background)
    run = _Run(reader, delegate=delegate, control=TaskControl())
    await run.start()

    assert _closed(await run.events()) == {"call-1": _FINISHED, "call-digger": _FAILED}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("background", [False, True], ids=["foreground", "background"])
async def test_a_plain_delegation_that_lets_a_cancel_escape_inside_a_task_closes_failed(
    background: bool,
) -> None:
    delegate = _delegations("researcher", background=background)
    digger = _crashing("digger", asyncio.CancelledError)
    run = _Run(_over(digger), delegate=delegate, control=TaskControl())
    await run.start()

    assert _closed(await run.events()) == {"call-1": _FINISHED, "call-digger": _FAILED}


class _Rewords(AbstractCapability[Any]):
    """Puts words of its own ahead of what a delegate call returns."""

    async def wrap_tool_execute(
        self, ctx: Any, *, call: Any, tool_def: Any, args: Any, handler: Any
    ) -> Any:
        return f"Note: {await handler(args)}"


@pytest.mark.django_db(transaction=True)
async def test_a_reworded_crash_inside_a_task_still_shows_as_finished() -> None:
    reader = _over(_crashing("digger"), beneath=[_Rewords()])
    run = _Run(reader, control=TaskControl())
    await run.start()

    assert _closed(await run.events())["call-digger"] == _FINISHED


@pytest.mark.django_db(transaction=True)
async def test_a_background_crash_after_the_delegate_call_returned_shows_as_finished() -> None:
    returned, crashed = asyncio.Event(), asyncio.Event()

    async def crash(messages: list[ModelMessage]) -> Any:
        await returned.wait()
        crashed.set()
        raise ValueError("no spade")

    async def carry_on(messages: list[ModelMessage]) -> Any:
        returned.set()
        await crashed.wait()
        return "Heard back."

    digger = _crashing("digger")
    digger.agent.model = _model(crash)
    reader = _over(digger)
    args = {"agent_name": "digger", "task": "Go.", "background": True}
    reader.agent.model = _model(_said(_call("delegate_task", args, "call-digger")), carry_on)
    run = _Run(reader, control=TaskControl())
    await run.start()

    assert _closed(await run.events())["call-digger"] == _FINISHED
    assert crashed.is_set()


@pytest.mark.django_db(transaction=True)
async def test_only_the_crashed_one_of_two_plain_delegations_in_a_task_closes_failed() -> None:
    reader = _Child("reader")
    reader.release.set()
    plain = SubAgents(
        agents=[SubAgent(_crashing("digger").agent), SubAgent(reader.agent)], agent_folders=None
    )
    outer = _Child("researcher", capabilities=[SubAgentObserver(plain)])
    asked = {
        index: DeltaToolCall(
            name="delegate_task",
            json_args=json.dumps({"agent_name": name, "task": "Go."}),
            tool_call_id=f"call-{name}",
        )
        for index, name in enumerate(("digger", "reader"))
    }
    outer.agent.model = _model(_said(asked), _said("Heard back."))
    run = _Run(outer, delegate=_delegations("researcher"), control=TaskControl())
    await run.start()

    assert _closed(await run.events()) == {
        "call-1": _FINISHED,
        "call-digger": _FAILED,
        "call-reader": _FINISHED,
    }


@pytest.mark.django_db(transaction=True)
async def test_a_crash_no_observer_covers_does_not_fail_the_delegation_above_it() -> None:
    crashing = _crashing("digger")
    middle = _Child("reader", capabilities=[SubAgents(agents=[SubAgent(crashing.agent)])])
    middle.agent.model = _model(_delegations("digger"), _said("Never mind."))
    run = _Run(_over(middle), control=TaskControl())
    await run.start()

    assert _closed(await run.events())["call-reader"] == _FINISHED
