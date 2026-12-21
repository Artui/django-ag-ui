from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django_ag_ui.agent.stopped_task_output import StoppedTaskOutput


def _settled(**fields: Any) -> SimpleNamespace:
    base = {"id": "t1", "agent_name": "researcher", "status": "finished", "outcome": "cancelled"}
    task = SimpleNamespace(**{**base, "user_stopped": False, "output": "harness words", **fields})
    return SimpleNamespace(task=task, event=None)


async def test_a_resumed_task_cancelled_later_by_the_model_is_not_worded_as_the_persons() -> None:
    observer = StoppedTaskOutput(None)
    observer.asked("t1")
    first, resumed = _settled(), _settled()

    await observer(first)
    await observer(resumed)

    assert first.task.output.startswith("A person stopped the sub-agent 'researcher'")
    assert resumed.task.output == "harness words"


def test_an_owner_gets_one_observer_that_keeps_its_own() -> None:
    owner = SimpleNamespace(observer=None)

    assert StoppedTaskOutput.on(owner) is StoppedTaskOutput.on(owner) is owner.observer
