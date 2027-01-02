from __future__ import annotations

from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy

from tests.agentapp.desk import DRAFT, DeskPolicy, answered, desk_agent, rows, send

pytestmark = pytest.mark.django_db


def _row(user: Any, monkeypatch: pytest.MonkeyPatch, hook: Any) -> dict[str, Any]:
    monkeypatch.setattr(DeskPolicy, "row_extras", hook, raising=False)
    return rows(user)["weekly"]


def test_the_policy_adds_keys_of_its_own_to_each_row(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = desk_agent("weekly", editor)
    plain = rows(editor)["weekly"]
    extras = {"acme_team": gettext_lazy("Sales"), "acme_cost": {"centre": 7}}
    added = {"acme_team": "Sales", "acme_cost": {"centre": 7}}

    assert _row(editor, monkeypatch, lambda self, request, agent: extras) == plain | added
    written = answered(send(editor, "put", DRAFT, to=agent))
    assert {key: written[key] for key in added} == added


@pytest.mark.parametrize("answer", [None, {}])
def test_an_empty_answer_adds_nothing(
    member: Any, monkeypatch: pytest.MonkeyPatch, answer: Any
) -> None:
    desk_agent("weekly", member)
    plain = rows(member)["weekly"]

    assert _row(member, monkeypatch, lambda self, request, agent: answer) == plain
    assert _row(member, monkeypatch, None) == plain


def test_an_async_answer_adds_nothing_and_is_logged(
    member: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def row_extras(self: Any, request: Any, agent: Any) -> dict[str, str]:
        return {"acme_team": "Sales"}

    desk_agent("weekly", member)

    assert "acme_team" not in _row(member, monkeypatch, row_extras)
    assert [record.levelname for record in caplog.records] == ["ERROR"]
    assert "DeskPolicy.row_extras is async" in caplog.text


def test_a_key_the_contract_might_take_is_refused(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk_agent("weekly", member)

    with pytest.raises(ImproperlyConfigured, match=r"DeskPolicy\.row_extras\(\).*\['team'\]"):
        _row(member, monkeypatch, lambda self, request, agent: {"team": 1, "acme_team": 2})
