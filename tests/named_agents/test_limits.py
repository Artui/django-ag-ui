from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from django_spec_agents.named_agents.utils import settle_duty

from tests.agentapp.desk import DRAFT, BareDeskPolicy, answered, desk_agent, rows, send
from tests.agentapp.models import DeskAgent

pytestmark = pytest.mark.django_db

_NONE = {"runUsd": None, "dayUsd": None, "ownTools": []}


def _row() -> dict[str, Any]:
    return DeskAgent.objects.values().get()


def _limit(user: Any, agent: Any, **limits: Any) -> Any:
    return send(user, "patch", {"limits": _NONE | limits}, to=agent)


def test_the_limits_replace_both_amounts_and_the_tools(admin: Any) -> None:
    agent = desk_agent("weekly", admin, charter_tools=["send_reminder"])

    row = answered(
        _limit(admin, agent, runUsd="0.50", dayUsd="12345678.1234", ownTools=["list_invoices"])
    )

    assert row["limits"] == {"runUsd": "0.5000", "dayUsd": "12345678.1234"}
    assert row["ownTools"] == ["list_invoices"]
    assert _row()["charter_day_usd"] == Decimal("12345678.1234")
    assert answered(_limit(admin, agent))["limits"] == {"runUsd": None, "dayUsd": None}


def test_an_amount_sent_back_as_it_was_read_is_kept(admin: Any) -> None:
    agent = desk_agent("weekly", admin, charter_run_usd=Decimal("0"))
    read = answered(send(admin))["agents"][0]["limits"]

    assert answered(_limit(admin, agent, **read))["limits"] == read


@pytest.mark.parametrize("key", ["runUsd", "dayUsd"])
@pytest.mark.parametrize(
    "amount",
    [
        "", "-1", "+1", "1e3", " 1", "1\n", ".5", "1.", "1.23456", "123456789", "NaN", "1,5",
        "\N{ARABIC-INDIC DIGIT ONE}", 1, 0.5, True, ...,
    ],
)  # fmt: skip
def test_an_amount_that_is_no_amount_names_its_key(admin: Any, key: str, amount: Any) -> None:
    agent = desk_agent("weekly", admin)
    before = _row()
    limits = _NONE | {key: amount}
    if amount is ...:
        del limits[key]

    assert answered(send(admin, "patch", {"limits": limits}, to=agent), 400)["field"] == key
    assert _row() == before


@pytest.mark.parametrize("tools", ["list_invoices", None, [1], [""], ["list_invoices", "nope"]])
def test_tools_the_agent_cannot_be_given_are_refused(admin: Any, tools: Any) -> None:
    agent = desk_agent("weekly", admin)
    before = _row()

    assert answered(_limit(admin, agent, ownTools=tools), 400)["field"] == "ownTools"
    assert _row() == before


def test_a_tool_the_agent_has_is_kept_when_the_mount_lost_it(admin: Any) -> None:
    agent = desk_agent("weekly", admin, charter_tools=["removed"])

    kept = answered(_limit(admin, agent, ownTools=["removed", "list_invoices"]))["ownTools"]

    assert kept == ["removed", "list_invoices"]


@pytest.mark.parametrize("limits", [None, [], "5"])
def test_limits_that_are_no_object_are_refused(admin: Any, limits: Any) -> None:
    agent = desk_agent("weekly", admin)

    assert answered(send(admin, "patch", {"limits": limits}, to=agent), 400)["field"] == "limits"


@pytest.mark.parametrize("key", ["runUsd", "dayUsd"])
def test_an_amount_nothing_counts_is_refused(
    admin: Any, key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(DeskAgent, "spending", None)
    agent = desk_agent("weekly", admin)

    assert answered(_limit(admin, agent, **{key: "1"}), 400)["field"] == key
    assert _row()["charter_run_usd"] is None
    assert answered(_limit(admin, agent, ownTools=["list_invoices"]))["ownTools"]


@pytest.mark.parametrize("has_hook", [True, False])
def test_an_editor_who_may_not_set_limits_changes_none(
    editor: Any, monkeypatch: pytest.MonkeyPatch, has_hook: bool
) -> None:
    if not has_hook:
        monkeypatch.setattr(DeskAgent, "policy", BareDeskPolicy())
    agent = desk_agent("weekly", editor)
    limits = {"runUsd": "9", "dayUsd": "9", "ownTools": ["send_reminder"]}

    answered(send(editor, "patch", {"limits": limits}, to=agent), 403)
    answered(send(editor, "patch", {"limits": "nonsense"}, to=agent), 403)
    answered(send(editor, "put", DRAFT | limits | {"limits": limits}, to=agent))

    row = _row()
    assert (row["charter_run_usd"], row["charter_day_usd"]) == (None, None)
    assert row["charter_tools"] == []


@pytest.mark.parametrize(
    ("stop", "said"),
    [(True, "Its own work was stopped"), (False, "Its own work failed too often in a row")],
)
@pytest.mark.parametrize("editable", [True, False])
def test_why_an_agent_was_paused_tells_its_limits_to_its_editors_only(
    member: Any, editor: Any, stop: bool, said: str, editable: bool
) -> None:
    desk_agent("weekly", editor, charter_max_failures=1)
    settle_duty(DeskAgent, "weekly", "spent $3.50 of $0.07", stop)

    def reason(user: Any) -> str:
        return rows(user, named_agent_editor=editable)["weekly"]["pausedReason"]

    assert reason(member) == f"{said}."
    assert reason(editor) == (f"{said}: spent $3.50 of $0.07" if editable else f"{said}.")


def test_a_reason_of_the_hosts_own_is_shown_to_everyone(member: Any) -> None:
    desk_agent("weekly", member, enabled=False, paused_reason="Audit: until Monday")

    assert rows(member)["weekly"]["pausedReason"] == "Audit: until Monday"
