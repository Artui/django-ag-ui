from __future__ import annotations

from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage

from tests.agent.test_a_resume_after_a_branch_keeps_no_result_without_its_call import (
    _answer,
    _approval,
    _AskingThread,
    _options,
    _question,
    _shape,
)
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)


class _Repeating(_AskingThread):
    """A thread whose runs all answer in the same words."""

    async def _stream(self, messages: list[ModelMessage], info: Any) -> Any:
        async for delta in super()._stream(messages, info):
            yield "ok" if isinstance(delta, str) else delta


@pytest.mark.parametrize("run_store", [True, False], ids=["run-store", "step-store-only"])
@pytest.mark.parametrize("killed", [False, True], ids=["saved", "killed"])
@pytest.mark.parametrize("ask", [_question, _approval], ids=["question", "approval"])
async def test_a_run_that_answered_a_call_is_told_from_a_branch_that_was_not_asked(
    ask: Any, killed: bool, run_store: bool
) -> None:
    """The resumed run made no call of its own: only the result shows that the thread lacks it."""
    thread = _Repeating(await _user_named("asker"), ask=ask, **_options("none", run_store))
    result, resume = _answer(ask)

    assert await thread.send("m1", [_user("m1", "m1")]) == 200
    thread.asks = True
    assert await thread.send("m2", [_user("m2", "m2")], "m1") == 200
    posted = [_user("n", "n"), *result]
    assert await thread.send("r0", posted, "m2", resume=resume, killed=killed) == 200
    assert await thread.send("r1", [_user("m2", "m2"), _user("n", "n")], "m1") == 200
    assert _shape(thread.row) == ["m1:m1", "assistant", "m2:m2", "n:n", "assistant"]
    assert await thread.send("r2", [_user("z", "z")], "r0") == 200

    answered = ["call:ask-1", "n:n", "result:ask-1", "assistant"]
    assert _shape(thread.row) == ["m1:m1", "assistant", "m2:m2", *answered, "z:z", "assistant"]
