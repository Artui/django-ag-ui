from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai_harness.sub_agents import SubAgent, SubAgents, TaskControl

from django_ag_ui import SubAgentObserver
from tests.agent.test_subagent_stop import _by_force, _by_stop, _Child, _delegations, _Run
from tests.agent.test_subagent_task_control import _call
from tests.agent.test_task_controls_view import _model, _said

_CANCELLED = ("SUBAGENT_ERROR", "cancelled")
_FAILED = ("SUBAGENT_ERROR", None)


def _over(inner: _Child, name: str = "researcher", beneath: Sequence[Any] = ()) -> _Child:
    """A sub-agent that hands its work to ``inner`` through a plain delegation of its own."""
    plain = SubAgents(agents=[SubAgent(inner.agent)], agent_folders=None, max_depth=5)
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
