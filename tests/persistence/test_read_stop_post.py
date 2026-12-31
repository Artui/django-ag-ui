from __future__ import annotations

from typing import Any

import pytest

from django_ag_ui.persistence.read_stop_post import read_stop_post
from django_ag_ui.persistence.types.run_stop import RunStop

_STOPPED = {"run_id": "r1", "reason": "round-limit"}
_RESULT = {"id": "m1", "role": "tool", "toolCallId": "c1", "content": "blue"}


def test_a_stop_is_read_with_its_results() -> None:
    post = read_stop_post({"stopped": {**_STOPPED, "limit": 1}, "results": [_RESULT]})

    assert not isinstance(post, str)
    assert (post.run_id, post.stop) == ("r1", RunStop("round-limit", 1))
    assert [one.model_dump(by_alias=True, exclude_none=True) for one in post.results] == [_RESULT]


@pytest.mark.parametrize(
    "stopped",
    [
        None,
        "round-limit",
        {"run_id": "r1"},
        {"run_id": "r1", "reason": "bored"},
        {"reason": "round-limit"},
        {**_STOPPED, "run_id": 5},
        {**_STOPPED, "limit": 0},
        {**_STOPPED, "limit": "10"},
        {**_STOPPED, "limit": True},
        {**_STOPPED, "limit": 2.5},
    ],
)
def test_a_reason_that_is_not_one_is_refused(stopped: Any) -> None:
    assert str(read_stop_post({"stopped": stopped})).startswith("'stopped' needs")


@pytest.mark.parametrize(
    "results",
    [
        None,
        {"c1": "blue"},
        ["blue"],
        [{**_RESULT, "role": "user"}],
        [{**_RESULT, "content": [{"type": "text", "text": "blue"}]}],
        [_RESULT, {**_RESULT, "id": "m2"}],
    ],
)
def test_results_that_are_not_tool_messages_are_refused(results: Any) -> None:
    post = read_stop_post({"stopped": _STOPPED, "results": results})

    assert str(post).startswith("'results' is a list")


def test_a_title_beside_a_stop_is_refused() -> None:
    assert "separate" in str(read_stop_post({"stopped": _STOPPED, "title": "Colours"}))
