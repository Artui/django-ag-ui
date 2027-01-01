from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils.translation import gettext_lazy

from django_ag_ui import agent_mention_source
from tests.agentapp.desk import DeskPolicy, answered, desk_agent, rows, send
from tests.agentapp.models import DeskAgent

pytestmark = pytest.mark.django_db


def test_an_editor_reads_an_agent_whole(admin: Any, editor: Any) -> None:
    agent = desk_agent(
        "weekly",
        editor,
        name="Weekly report",
        description="Sums up.",
        instructions="Be brief.",
        charter_tools=["list_invoices"],
        charter_run_usd=Decimal("0.5"),
    )

    body = answered(send(admin))

    assert body["agents"] == [
        {
            "id": str(agent.pk),
            "handle": "weekly",
            "name": "Weekly report",
            "description": "Sums up.",
            "instructions": "Be brief.",
            "state": "on",
            "pausedReason": "",
            "sponsor": "Eve Ray",
            "ownTools": ["list_invoices"],
            "canMention": False,
            "canWrite": True,
            "canSetLimits": True,
            "limits": {"runUsd": "0.5000", "dayUsd": None},
        }
    ]
    assert body["canCreate"] is True


def test_a_member_reads_the_same_agent_without_its_limits(member: Any, editor: Any) -> None:
    desk_agent("weekly", editor, instructions="Be brief.", charter_run_usd=Decimal("0.5"))

    body = answered(send(member))

    row = body["agents"][0]
    assert row["instructions"] == "Be brief."
    assert (row["canWrite"], row["canSetLimits"]) == (False, False)
    assert "limits" not in row
    assert "grantable" not in body
    assert body["canCreate"] is False


def test_an_editor_who_may_not_set_the_limits_reads_them(editor: Any) -> None:
    desk_agent("weekly", editor, charter_day_usd=Decimal("12345678.9"))

    body = answered(send(editor))

    assert body["agents"][0]["canSetLimits"] is False
    assert body["agents"][0]["limits"] == {"runUsd": None, "dayUsd": "12345678.9000"}
    assert "grantable" not in body


def test_a_zero_amount_has_no_exponent(editor: Any) -> None:
    desk_agent("weekly", editor, charter_run_usd=Decimal("0"))

    assert rows(editor)["weekly"]["limits"]["runUsd"] == "0.0000"


def test_what_may_be_granted_says_which_tool_still_asks(admin: Any) -> None:
    desk_agent("weekly", admin)
    with override_settings(DJANGO_AG_UI={"TOOL_GUARD": {"ENABLED": True}}):
        guarded = answered(send(admin))["grantable"]

    assert guarded == [
        {"name": "list_invoices", "destructive": False},
        {"name": "send_reminder", "destructive": True},
    ]


def test_an_agent_of_another_mount_is_absent(editor: Any) -> None:
    desk_agent("here", editor)
    desk_agent("there", editor, agent_id="other")

    assert list(rows(editor)) == ["here"]
    assert list(rows(editor, id="other")) == ["there"]


def test_a_visible_that_repeats_an_agent_lists_it_once(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk_agent("weekly", editor)
    monkeypatch.setattr(DeskPolicy, "visible", lambda self, request: [*DeskAgent.objects.all()] * 2)

    assert len(answered(send(editor))["agents"]) == 1


@pytest.mark.parametrize(
    ("enabled", "reason", "state", "said"),
    [
        (True, "", "on", ""),
        (True, "Left over.", "on", ""),
        (False, "", "off", ""),
        (False, "  ", "off", ""),
        (False, "It failed.", "paused", "It failed."),
    ],
)
def test_the_state_of_an_agent(
    member: Any, enabled: bool, reason: str, state: str, said: str
) -> None:
    agent = desk_agent("weekly", member)
    DeskAgent.objects.filter(pk=agent.pk).update(enabled=enabled, paused_reason=reason)

    row = rows(member)["weekly"]

    assert (row["state"], row["pausedReason"]) == (state, said)


def test_a_missing_text_is_an_empty_string(member: Any) -> None:
    desk_agent("weekly", member, description=None)

    row = rows(member)["weekly"]

    assert (row["name"], row["description"], row["instructions"]) == ("", "", "")
    assert "shownName" not in row


@pytest.mark.parametrize(
    ("name", "worded", "shown"),
    [
        ("Weekly", "Weekly (Acme)", "Weekly (Acme)"),
        ("Weekly", gettext_lazy("Weekly"), None),
        ("Weekly", gettext_lazy("Monthly"), "Monthly"),
        ("", "weekly", None),
        ("", "The weekly one", "The weekly one"),
        (" ", "weekly", "weekly"),
    ],
)
def test_a_name_the_model_words_itself_is_sent_beside_the_stored_one(
    member: Any, monkeypatch: pytest.MonkeyPatch, name: str, worded: Any, shown: str | None
) -> None:
    desk_agent("weekly", member, name=name)
    monkeypatch.setattr(DeskAgent, "shown_name", lambda self: worded)

    row = rows(member)["weekly"]

    assert (row["name"], row.get("shownName")) == (name, shown)


def test_an_agent_nobody_answers_for_has_no_sponsor(member: Any) -> None:
    desk_agent("weekly")

    assert "sponsor" not in rows(member)["weekly"]


def test_a_sponsor_without_a_full_name_is_shown_by_the_user_name(member: Any) -> None:
    desk_agent("weekly", member)

    assert rows(member)["weekly"]["sponsor"] == "mo"


def test_more_agents_cost_no_more_queries(admin: Any) -> None:
    def cost() -> int:
        with CaptureQueriesContext(
            connection,
        ) as queries:
            answered(send(admin, mentions=[agent_mention_source(DeskAgent)]))
        return len(queries)

    desk_agent("first", User.objects.create_user("sponsor-0"))
    for_one = cost()
    for number in range(1, 5):
        desk_agent(f"more-{number}", User.objects.create_user(f"sponsor-{number}"))

    # The agents, the agents again as the mention source finds them, and their sponsors.
    assert (for_one, cost()) == (3, 3)


def test_a_sponsor_the_policy_selected_is_not_read_again(
    admin: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk_agent("first", admin)
    joined = DeskAgent.objects.select_related("sponsor")
    monkeypatch.setattr(DeskPolicy, "visible", lambda self, request: joined.all())
    with CaptureQueriesContext(connection) as queries:
        answered(send(admin))

    assert len(queries) == 1


def test_an_async_yes_is_a_no(admin: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    async def yes(self: Any, request: Any, agent: Any) -> bool:
        return True

    desk_agent("weekly", admin)
    sources = {"mentions": [agent_mention_source(DeskAgent)]}
    for hook, flags in (
        ("can_mention", (False, True, True)),
        ("can_set_limits", (True, True, False)),
        ("can_write", (True, False, False)),
    ):
        with monkeypatch.context() as patched:
            patched.setattr(DeskPolicy, hook, yes)
            row = rows(admin, **sources)["weekly"]
        assert (row["canMention"], row["canWrite"], row["canSetLimits"]) == flags, hook
