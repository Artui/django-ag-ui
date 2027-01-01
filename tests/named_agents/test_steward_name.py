from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy
from django_spec_agents.named_agents.disable_agents_without_steward import (
    disable_agents_without_steward,
)

from tests.agentapp.desk import DeskPolicy, desk_agent, rows
from tests.agentapp.models import DeskAgent

pytestmark = pytest.mark.django_db


def _steward(user: Any, monkeypatch: pytest.MonkeyPatch, hook: Any) -> Any:
    monkeypatch.setattr(DeskPolicy, "steward_name", hook, raising=False)
    return rows(user)["weekly"].get("steward")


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

    assert _steward(member, monkeypatch, lambda self, request, agent: answer) == shown


def test_without_the_method_the_account_is_named(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk_agent("weekly", member)

    assert _steward(member, monkeypatch, None) == "mo"


def test_an_async_answer_names_nobody_and_is_logged(
    member: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def steward_name(self: Any, request: Any, agent: Any) -> str:
        return "The help desk"

    desk_agent("weekly", member)

    assert _steward(member, monkeypatch, steward_name) is None
    assert [record.levelname for record in caplog.records] == ["ERROR"]
    assert "DeskPolicy.steward_name is async" in caplog.text


def test_it_is_asked_once_for_each_agent_that_has_a_steward(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def steward_name(self: Any, request: Any, agent: Any) -> str:
        asked.append(agent.handle)
        return "The help desk"

    desk_agent("weekly", member)
    desk_agent("orphan")
    _steward(member, monkeypatch, steward_name)

    assert asked == ["weekly"]


def test_why_an_agent_without_steward_was_paused_does_not_name_its_steward(editor: Any) -> None:
    gone = User.objects.create_user("gus@example.com", first_name="Gus", last_name="Gone")
    desk_agent("weekly", gone)
    assert disable_agents_without_steward(DeskAgent) == ["weekly"]

    row = rows(editor)["weekly"]

    assert (row["pausedReason"], row["steward"]) == ("No one may answer for it now.", "Gus Gone")


def test_a_reason_saved_before_the_word_changed_does_not_name_the_steward_either(
    editor: Any,
) -> None:
    agent = desk_agent("weekly", User.objects.create_user("gus@example.com"), enabled=False)
    said = "gus@example.com is its sponsor. No one may answer for it now."
    DeskAgent.objects.filter(pk=agent.pk).update(paused_reason=said)

    assert rows(editor)["weekly"]["pausedReason"] == "No one may answer for it now."


def test_a_reason_of_the_projects_own_is_shown_whole(editor: Any) -> None:
    agent = desk_agent("weekly", User.objects.create_user("gus@example.com"), enabled=False)
    said = "The desk closed. No one may answer for it now."
    DeskAgent.objects.filter(pk=agent.pk).update(paused_reason=said)

    assert rows(editor)["weekly"]["pausedReason"] == said
