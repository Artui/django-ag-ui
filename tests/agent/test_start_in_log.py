from __future__ import annotations

from typing import Any

import pytest
from ag_ui.core import UserMessage

from django_ag_ui.agent.start_in_log import start_in_log

_ASKED: dict[str, Any] = {"id": "u1", "role": "user"}
_SENT = [UserMessage(id="u2", content="u2"), UserMessage(id="u3", content="u3")]


@pytest.mark.parametrize(
    ("ahead", "start"),
    [
        ([_ASKED], ("u2",)),
        ([{"id": "cut"}], ("u2",)),
        ([], ()),
        ([{"id": "c", "role": "activity"}], ()),
        ([{"id": "s", "role": "system"}, {"id": "d", "role": "developer"}], ()),
        ([{**_ASKED, "metadata": {"named_by_server": True}}], ()),
        ([{**_ASKED, "metadata": None}], ("u2",)),
    ],
    ids=["a-turn", "a-file-cut-off", "nothing", "activity", "system", "named", "no-metadata"],
)
def test_the_post_began_after_turns_only_where_the_log_holds_some(
    ahead: list[dict[str, Any]], start: tuple[str, ...]
) -> None:
    copy = {"messages": [*ahead, {"id": "u2", "role": "user"}, {"id": "u3", "role": "user"}]}

    assert start_in_log(copy, _SENT) == start


def test_a_copy_without_what_was_sent_names_no_start() -> None:
    assert start_in_log({"messages": [_ASKED]}, _SENT) == ()
