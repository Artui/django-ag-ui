from __future__ import annotations

import pytest

from tests.agent.test_a_resume_after_a_branch_keeps_no_result_without_its_call import (
    _answer,
    _approval,
    _AskingThread,
    _options,
    _question,
    _shape,
    _stored,
    _user,
    _user_named,
)
from tests.agent.without_thread_copies import without_thread_copies

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def _older_logs(monkeypatch: pytest.MonkeyPatch) -> None:
    without_thread_copies(monkeypatch)


@pytest.mark.parametrize("capabilities", ["sliding-1", "sliding-3"])
async def test_a_result_is_dropped_where_an_edit_cut_its_call(capabilities: str) -> None:
    options = _options(capabilities, True)
    thread = _AskingThread(await _user_named("asker"), ask=_question, **options)
    first = {"id": "res-0", "role": "tool", "toolCallId": "ask-0", "content": "red"}
    result, _ = _answer(_question)

    assert await thread.send("m1", [_user("m1", "m1")]) == 200
    thread.asks, thread.call = True, "ask-0"
    assert await thread.send("m2", [_user("m2", "m2")], "m1") == 200
    assert await thread.send("r0", [first], "m2", looks=True) == 200
    thread.asks, thread.call = True, result[0]["toolCallId"]
    assert await thread.send("m3", [_user("m3", "m3")], "r0") == 200
    assert await thread.send("r1", result, "m3", killed=True, looks=True, fails=True) == 200
    assert await thread.send("r2", [_user("m2", "m2 edited")], "r1") == 200

    assert await _stored(thread) == ["m1:m1", "assistant", "m2:m2 edited", "assistant"]


async def test_the_question_an_edited_prompt_was_posted_after_stays() -> None:
    thread = _AskingThread(await _user_named("asker"), ask=_approval, **_options("sliding-1", True))
    _, resume = _answer(_approval)
    for turn in (1, 2, 3):
        source = f"m{turn - 1}" if turn > 1 else None
        assert await thread.send(f"m{turn}", [_user(f"m{turn}", "m")], source, looks=True) == 200
    thread.asks = True
    assert await thread.send("m4", [_user("m4", "m")], "m3") == 200
    before = _shape(thread.row)
    assert await thread.send("r0", [_user("n", "n")], "m4", resume=resume, killed=True) == 200

    assert await thread.send("r1", [_user("n", "n edited")], "r0") == 200

    assert _shape(thread.row) == [*before, "n:n edited", "assistant"]
