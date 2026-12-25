from __future__ import annotations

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


async def test_a_run_that_gave_its_approval_back_does_not_run_the_call() -> None:
    claims = _claims_on(_Noting())
    ran: list[Any] = []

    async def handler(args: Any) -> None:
        ran.append(args)

    assert await claims.take() is None
    await claims.give_back()

    with pytest.raises(RuntimeError, match="another run took the approval of call 'c-1'"):
        call = ToolCallPart("purge", {}, "c-1")
        await claims.wrap_tool_execute(
            cast("Any", None),
            call=call,
            tool_def=ToolDefinition(name="purge"),
            args={},
            handler=handler,
        )

    assert ran == []
