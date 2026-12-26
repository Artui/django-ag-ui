from __future__ import annotations

import json
from typing import Any

import pytest

from tests.agent.test_an_approval_of_a_call_that_asks_again import (
    _EDITED,
    _YES,
    _asked_again,
    _posted,
)
from tests.agent.test_an_approval_posted_with_the_whole_thread import _each_mount

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("alone", [_YES, _EDITED], ids=["plain", "edited"])
@pytest.mark.parametrize(
    "pair", [[_YES, _EDITED], [_EDITED, _YES]], ids=["plain-first", "edited-first"]
)
@_each_mount
async def test_the_pair_is_refused_and_either_one_alone_then_runs_the_call(
    mount: str, pair: list[Any], alone: Any
) -> None:
    """Each would run the held call the same way, but as sent they are two answers."""
    thread = await _asked_again(mount, _EDITED)

    response = await thread.answered("refused", *_posted(), answers=pair)

    assert (response.status_code, thread.ran) == (400, ["older"])
    assert json.loads(response.content)["interrupt_ids"] == ["int-c-1"]
    frames = await thread.post("third", *_posted(), answers=[alone])
    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["older", "older"])
