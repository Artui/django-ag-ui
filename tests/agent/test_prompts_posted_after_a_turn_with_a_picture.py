from __future__ import annotations

from typing import Any

import pytest

from tests.agent.replay.play import _Player
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _painting() -> _Played:
    played = _Played()
    paints = Step("r0", None, kind="", posted=[], whole=False, script=["paint"], killed=False)
    played._player = _Player(Sequence("painted", None, [paints]), played.user)
    return played


def _said(played: _Played) -> list[str]:
    return [
        "picture" if message["role"] == "activity" else str(message.get("content"))
        for message in played.thread
    ]


async def test_the_answer_stays_when_its_prompt_is_posted_again_beside_a_new_one() -> None:
    played = _painting()
    await played.run("r0", None, "u1", "paint A0")
    await played.run("r1", "r0", "u1 u3", "A1")
    await played.run("r2", "r0", "u5", "A2")

    await played.run("r3", "r1", "u4", "A3")

    kept = ["u1", "picture", "A0"]
    assert _said(played) == [*kept, "u3", "A1", "u4", "A3"]


async def test_the_model_reads_an_edit_posted_beside_a_new_prompt() -> None:
    played = _painting()
    await played.run("r0", None, "u1 u2", "paint A0")

    await played.run("r1", "r0", "u2* u3", "A1")

    assert "u2 edited" in str(played._player._read[-1])


_FILE = {"media_type": "image/png", "url": "data:image/png;base64,aGk="}


@pytest.mark.parametrize(
    ("kind", "content"), [("pydantic_ai_file", _FILE), ("report", {"title": "Report"})]
)
async def test_what_followed_a_prompt_goes_with_it_when_the_client_posts_the_thread_without_it(
    kind: str, content: dict[str, Any]
) -> None:
    played = _painting()
    await played.run("r0", None, "u1", "A0")
    shown = {"id": "shown", "role": "activity", "activityType": kind, "content": content}
    asked = {"id": "host", "role": "user", "content": "host"}
    await played.run("r1", "r0", "u2", "A1")
    await played.host(lambda messages: [*messages[:2], asked, shown, *messages[2:]])

    await played.run("r2", "r1", "ALL u3", "A2")

    assert _said(played) == ["u1", "A0", "u2", "A1", "u3", "A2"]
