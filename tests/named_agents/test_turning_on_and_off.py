from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User

from tests.agentapp.desk import DeskPolicy, answered, desk_agent, send
from tests.agentapp.models import DeskAgent

pytestmark = pytest.mark.django_db

_ON = {"enabled": True}
_ANSWER = {"enabled": True, "answerForIt": True}


@pytest.fixture
def gone(db: None) -> Any:
    """Someone whom ``steward_valid`` no longer admits."""
    return User.objects.create_user("gus", last_name="Gone")


def _off(steward: Any, reason: str = "") -> DeskAgent:
    agent = desk_agent("weekly", steward)
    DeskAgent.objects.update(enabled=False, paused_reason=reason)
    return agent


def _row() -> dict[str, Any]:
    return DeskAgent.objects.values().get()


def test_an_agent_is_turned_off_and_on(editor: Any) -> None:
    agent = desk_agent("weekly", editor)

    assert answered(send(editor, "patch", {"enabled": False}, to=agent))["state"] == "off"
    assert answered(send(editor, "patch", _ON, to=agent))["state"] == "on"


def test_turning_off_a_paused_agent_keeps_its_reason(editor: Any) -> None:
    agent = _off(editor, "It failed.")

    off = answered(send(editor, "patch", {"enabled": False}, to=agent))
    on = answered(send(editor, "patch", _ON, to=agent))

    assert (off["state"], off["pausedReason"]) == ("paused", "It failed.")
    assert (on["state"], on["pausedReason"]) == ("on", "")
    assert _row()["paused_reason"] == ""


def test_an_agent_whose_steward_left_needs_one_who_answers(editor: Any, gone: Any) -> None:
    agent = _off(gone, "It failed.")
    before = _row()

    for body in (_ON, {"enabled": True, "answerForIt": False}):
        assert answered(send(editor, "patch", body, to=agent), 409)["code"] == "needs_steward"
        assert _row() == before
    row = answered(send(editor, "patch", _ANSWER, to=agent))

    assert (row["state"], row["steward"]) == ("on", "Eve Ray")
    assert _row()["steward_id"] == editor.pk


def test_an_agent_that_is_on_and_lost_its_steward_is_a_conflict_too(editor: Any) -> None:
    agent = desk_agent("weekly")

    answered(send(editor, "patch", _ON, to=agent), 409)
    assert answered(send(editor, "patch", _ANSWER, to=agent))["steward"] == "Eve Ray"


def test_a_caller_who_may_not_answer_gets_the_same_conflict(gone: Any) -> None:
    gone.is_staff = True
    gone.save()
    agent = _off(None)
    before = _row()

    first = answered(send(gone, "patch", _ON, to=agent), 409)

    assert answered(send(gone, "patch", _ANSWER, to=agent), 409) == first
    assert _row() == before


def test_an_anonymous_caller_answers_for_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DeskPolicy, "can_write", lambda self, request, agent: True)
    agent = _off(None)

    answered(send(AnonymousUser(), "patch", _ANSWER, to=agent, require_authenticated=False), 409)
    assert _row()["steward_id"] is None


def test_a_steward_who_still_answers_is_not_replaced(editor: Any, member: Any) -> None:
    agent = _off(member)

    assert answered(send(editor, "patch", _ANSWER, to=agent))["steward"] == "mo"
    assert _row()["steward_id"] == member.pk


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, None),
        ({"answerForIt": True}, None),
        ({"enabled": True, "limits": {}}, None),
        ({"enabled": "yes"}, "enabled"),
        ({"enabled": None}, "enabled"),
        ({"enabled": True, "answerForIt": 1}, "answerForIt"),
    ],
)
def test_a_patch_that_is_not_one_switch_is_refused(
    editor: Any, body: dict[str, Any], field: str | None
) -> None:
    agent = desk_agent("weekly", editor)
    before = _row()

    assert answered(send(editor, "patch", body, to=agent), 400).get("field") == field
    assert _row() == before


@pytest.mark.parametrize("body", [[], "on", None])
def test_a_body_that_is_no_object_is_refused(editor: Any, body: Any) -> None:
    agent = desk_agent("weekly", editor)
    sent = body if body is not None else 0

    assert "field" not in answered(send(editor, "patch", sent, to=agent), 400)
