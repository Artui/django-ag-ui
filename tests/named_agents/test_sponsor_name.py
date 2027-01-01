from __future__ import annotations

from typing import Any

import pytest
from django.utils.translation import gettext_lazy

from tests.agentapp.desk import DeskPolicy, desk_agent, rows

pytestmark = pytest.mark.django_db


def _sponsor(user: Any, monkeypatch: pytest.MonkeyPatch, hook: Any) -> Any:
    monkeypatch.setattr(DeskPolicy, "sponsor_name", hook, raising=False)
    return rows(user)["weekly"].get("sponsor")


@pytest.mark.parametrize(
    ("answer", "shown"),
    [
        (" The help desk ", "The help desk"),
        (gettext_lazy("Help desk"), "Help desk"),
        ("", None),
        ("  ", None),
        (None, None),
    ],
)
def test_the_policy_words_who_answers_for_an_agent(
    member: Any, monkeypatch: pytest.MonkeyPatch, answer: Any, shown: str | None
) -> None:
    desk_agent("weekly", member)

    assert _sponsor(member, monkeypatch, lambda self, request, agent: answer) == shown


def test_without_the_method_the_account_is_named(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk_agent("weekly", member)

    assert _sponsor(member, monkeypatch, None) == "mo"


def test_an_async_answer_names_nobody_and_is_logged(
    member: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def sponsor_name(self: Any, request: Any, agent: Any) -> str:
        return "The help desk"

    desk_agent("weekly", member)

    assert _sponsor(member, monkeypatch, sponsor_name) is None
    assert [record.levelname for record in caplog.records] == ["ERROR"]
    assert "DeskPolicy.sponsor_name is async" in caplog.text


def test_it_is_asked_once_for_each_agent_that_has_a_sponsor(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def sponsor_name(self: Any, request: Any, agent: Any) -> str:
        asked.append(agent.handle)
        return "The help desk"

    desk_agent("weekly", member)
    desk_agent("orphan")
    _sponsor(member, monkeypatch, sponsor_name)

    assert asked == ["weekly"]
