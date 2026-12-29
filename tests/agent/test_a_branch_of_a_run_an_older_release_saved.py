from __future__ import annotations

from typing import Any

import pytest

from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_branch_shows_the_files_its_model_read import (
    _CASES,
    _Mount,
    _prompt,
    _shows,
)
from tests.agent.test_resumed_history_through_the_view import _user_named

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize(("first", "again"), _CASES.values(), ids=_CASES)
async def test_a_branch_whose_steps_list_no_prompts_shows_the_file_its_model_read(
    first: Any, again: Any
) -> None:
    mount = _Mount(await _user_named("brancher"), logged=False)
    await mount.run("r1", _prompt("u1", first))
    await mount.run("r2", _prompt("u1", again), source="r1")
    await saved_by_an_older_release()

    await mount.run("r3", _prompt("u3", "three"), source="r1")

    assert mount.read == _shows(first)
    assert mount.shown == {"u1": _shows(first), "u3": ["three"]}
