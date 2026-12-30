from __future__ import annotations

from collections.abc import Sequence

import pytest
from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    DeveloperMessage,
    Message,
    SystemMessage,
    UserMessage,
)

from django_ag_ui.agent.shown_from import shown_from


def _said(names: str) -> list[Message]:
    """``u1`` asks and ``a1`` answers; ``x1=hi`` says ``hi`` under the id ``x1``."""
    out: list[Message] = []
    for one in names.split():
        name, _, text = one.partition("=")
        kind = UserMessage if name.startswith("u") else AssistantMessage
        out.append(kind(id=name, content=text or name))
    return out


_STORED = _said("u1 a1 u2 a2 u3 a3")


@pytest.mark.parametrize(
    ("posted", "starts", "at"),
    [
        ("u9", (), 6),
        ("u9 a9 u10", (), 6),
        ("u1 a1 u2 a2 u3 a3 u4", ("u3",), 0),
        ("u1", ("u3",), 0),
        ("u2 a2 u3 a3 u4", ("u3",), 0),
        ("u3 a3 u4", ("u3",), 4),
        ("u3 a3 u4", (), 0),
        ("u3 a3 u4", ("u2", "u3"), 4),
        ("u2 a2 u4", ("u2", "u3"), 2),
        ("a3 u4", ("u3",), 4),
        ("u3", ("u3", "gone"), 4),
        ("ux=u1 ax=a1 u4", (), 0),
        ("ux=u3 ax=a3 u4", ("u3",), 4),
        ("ux=u3 uy=u4", ("u3",), 6),
        ("ux=u3 ax=a2 u4", ("u3",), 6),
        ("ux=u2 ax=a3 u4", ("u3",), 6),
        ("", (), 6),
    ],
)
def test_the_part_a_post_stands_for_begins_at_the_last_start_it_shows(
    posted: str, starts: Sequence[str], at: int
) -> None:
    assert shown_from(_STORED, _said(posted), starts) == at


def test_a_prompt_with_the_id_of_an_answer_shows_no_turn() -> None:
    assert shown_from(_STORED, [UserMessage(id="a2", content="new")], ()) == 6


@pytest.mark.parametrize(
    "aside",
    [
        SystemMessage(id="s", content="Be brief."),
        DeveloperMessage(id="s", content="Be brief."),
        ActivityMessage(id="s", activity_type="chart", content={}),
        AssistantMessage(id="s", content="a", subagent_run_id="sub"),
    ],
    ids=["system", "developer", "activity", "sub-agent"],
)
def test_what_a_client_holds_beside_its_turns_shows_none(aside: Message) -> None:
    assert shown_from([aside, *_STORED], [aside, UserMessage(id="u9", content="new")], ()) == 7
