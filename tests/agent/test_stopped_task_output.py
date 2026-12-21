from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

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


class _Sealed(SimpleNamespace):
    """A harness record whose ``output`` cannot be set, as a frozen or slotted one is."""

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "output":
            raise self.failure
        super().__setattr__(name, value)


async def test_a_task_whose_output_cannot_be_set_still_reaches_the_applications_observer() -> None:
    told: list[Any] = []

    async def application(notice: Any) -> None:
        told.append(notice)

    notice = _settled(user_stopped=True)
    notice.task = _Sealed(**vars(notice.task), failure=AttributeError("output"))

    await StoppedTaskOutput(application)(notice)

    assert told == [notice]


async def test_an_observer_whose_wording_fails_for_another_reason_still_forwards_then_raises() -> (
    None
):
    told: list[Any] = []

    async def application(notice: Any) -> None:
        told.append(notice)

    notice = _settled(user_stopped=True)
    notice.task = _Sealed(**vars(notice.task), failure=RuntimeError("no"))

    with pytest.raises(RuntimeError):
        await StoppedTaskOutput(application)(notice)

    assert told == [notice]


class _ReadFails:
    @property
    def observer(self) -> Any:
        raise AttributeError("observer")


class _SetFails:
    observer = None

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(name)


@pytest.mark.parametrize("owner", [_ReadFails(), _SetFails()], ids=["read", "set"])
def test_an_owner_whose_observer_cannot_be_chained_is_left_as_it_is(owner: Any) -> None:
    assert StoppedTaskOutput.on(owner) is None
