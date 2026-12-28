from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest
from pydantic_ai.messages import PartStartEvent, TextPart, ToolCallPart
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.agent.claimed_approvals import ClaimedApprovals
from django_ag_ui.agent.django_agui_view import RUN_LEASE


class _Noting:
    """The three methods of a store that hands out approvals, noting what is asked of it."""

    def __init__(self) -> None:
        self.noted: list[str] = []

    async def claim_approval(self, **claim: Any) -> bool:
        self.noted.append("claimed")
        return True

    async def release_approval(self, **claim: Any) -> bool:
        self.noted.append("released")
        return True

    async def settle_approval(self, **claim: Any) -> bool:
        self.noted.append("settled")
        return "released" not in self.noted


class _Shared:
    """Claims as a step store keeps them: written at once, and answered a turn later."""

    def __init__(self) -> None:
        self.holders: dict[str, str] = {}

    async def claim_approval(self, *, tool_call_id: str, claimed_by: str, **claim: Any) -> bool:
        taken = self.holders.setdefault(tool_call_id, claimed_by) == claimed_by
        await asyncio.sleep(0)
        return taken

    async def release_approval(self, *, tool_call_id: str, claimed_by: str, **claim: Any) -> bool:
        if self.holders.get(tool_call_id) != claimed_by:
            return False
        del self.holders[tool_call_id]
        return True


def _claims_on(steps: Any) -> ClaimedApprovals:
    return ClaimedApprovals(
        steps, asked_by="first", calls=["c-1"], run_id="second", lease=RUN_LEASE
    )


async def test_a_stream_left_early_is_closed_before_its_approval_is_given_back() -> None:
    steps = _Noting()
    claims = _claims_on(steps)

    async def events() -> Any:
        try:
            yield "one"
            yield "two"
        finally:
            steps.noted.append("closed")

    inner = events()
    await claims.take()
    stream = cast("Any", claims.until_closed(inner))
    assert await anext(stream) == "one"

    await stream.aclose()

    assert steps.noted == ["claimed", "closed", "released"]


async def test_an_approval_is_settled_once_and_not_given_back_after() -> None:
    steps = _Noting()
    claims = _claims_on(steps)
    await claims.take()

    for _ in range(2):
        event = PartStartEvent(index=0, part=TextPart("done"))
        await claims.on_event(cast("Any", None), event=event)
    await claims.give_back()

    assert steps.noted == ["claimed", "settled"]


async def _start(claims: ClaimedApprovals, ran: list[str], call: str = "c-1") -> None:
    async def handler(args: Any) -> None:
        ran.append(call)

    await claims.wrap_tool_execute(
        cast("Any", None),
        call=ToolCallPart("purge", {}, call),
        tool_def=ToolDefinition(name="purge"),
        args={},
        handler=handler,
    )


async def test_a_run_that_gave_its_approval_back_does_not_run_the_call() -> None:
    claims = _claims_on(_Noting())
    ran: list[str] = []
    assert await claims.take() is None
    await claims.give_back()

    with pytest.raises(RuntimeError, match="another run took the approval of call 'c-1'"):
        await _start(claims, ran)

    assert ran == []


class _Reopening(_Noting):
    """Fails the first ``failures`` reopenings, and answers a settling when ``answers`` is set."""

    def __init__(self, failures: int = 0) -> None:
        super().__init__()
        self.failures = failures
        self.answers = asyncio.Event()

    async def settle_approval(self, **claim: Any) -> bool:
        self.noted.append("settled")
        await self.answers.wait()
        return True

    async def reopen_approval(self, *, tool_call_id: str, **claim: Any) -> bool:
        self.noted.append(f"reopened {tool_call_id}")
        # Any settling still on its way is answered before this returns.
        self.answers.set()
        await asyncio.sleep(0.01)
        if self.failures:
            self.failures -= 1
            raise RuntimeError("no database")
        return True


@pytest.mark.parametrize(("failures", "tries"), [(0, 1), (2, 3), (3, 3)])
async def test_an_approval_that_could_not_be_reopened_is_tried_again(
    failures: int, tries: int, caplog: pytest.LogCaptureFixture
) -> None:
    steps = _Reopening(failures)
    claims = _claims_on(steps)
    await claims.take()
    starting = asyncio.ensure_future(_start(claims, []))
    await asyncio.sleep(0)
    starting.cancel()
    await asyncio.gather(starting, return_exceptions=True)

    await claims.give_back()

    assert steps.noted == ["claimed", "settled", *["reopened c-1"] * tries]
    assert ("could not give back the approval of c-1" in caplog.text) is (failures == 3)


async def test_calls_settled_while_their_approvals_are_given_back_do_not_run() -> None:
    steps = _Reopening()
    claims = ClaimedApprovals(
        steps, asked_by="first", calls=["c-1", "c-2"], run_id="second", lease=RUN_LEASE
    )
    ran: list[str] = []
    await claims.take()
    starting = [asyncio.ensure_future(_start(claims, ran, call)) for call in ("c-1", "c-2")]
    await asyncio.sleep(0)

    await claims.give_back()
    async with asyncio.timeout(5):
        ended = await asyncio.gather(*starting, return_exceptions=True)

    assert [type(error) for error in ended] == [RuntimeError] * 2
    assert steps.noted[-2:] == ["reopened c-1", "reopened c-2"]
    assert ran == []


async def test_of_two_requests_naming_the_same_calls_in_opposite_order_one_takes_both() -> None:
    steps = _Shared()
    requests = [
        ClaimedApprovals(steps, asked_by="first", calls=calls, run_id="second", lease=RUN_LEASE)
        for calls in (["c-1", "c-2"], ["c-2", "c-1"])
    ]

    lost = await asyncio.gather(*(request.take() for request in requests))

    assert lost == [None, "c-1"]
    assert sorted(steps.holders) == ["c-1", "c-2"]
    assert len(set(steps.holders.values())) == 1
