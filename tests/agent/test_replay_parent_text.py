from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.agent.test_replay_against_client import (
    _asked,
    _asking,
    _begin,
    _echoing,
    _finish,
    _from_everywhere,
    _reasoning,
    _reply,
    pytestmark,  # noqa: F401 - the same need for node and `npm ci`
)

_THREAD = [_asking("a0", "k0"), {"id": "a1", "role": "assistant", "content": "earlier"}]
_CALL = _asked("k2", parentMessageId="a1")


@pytest.mark.parametrize(
    "run",
    [
        pytest.param([*_begin(), _reply("r1", "k0"), *_CALL, *_finish()], id="the call last"),
        pytest.param(
            [*_begin(), _reply("r1", "k0"), *_CALL, *_reasoning("g1", "hm"), *_finish()],
            id="a thought last",
        ),
        pytest.param(
            _echoing([*_begin(), _reply("r1", "k0"), *_CALL, *_finish()], _THREAD),
            id="the thread echoed",
        ),
    ],
)
def test_an_earlier_message_a_late_answer_precedes_keeps_its_text_under_a_new_call(
    run: list[dict[str, Any]], tmp_path: Path
) -> None:
    found = _from_everywhere(run, _THREAD, tmp_path)

    held = next(m for m in found["live"] if m["id"] == "a1")
    assert (held["content"], [c["id"] for c in held["toolCalls"]]) == ("earlier", ["k2"])
    assert (found["wrong"], found["refused"]) == ([], {})
