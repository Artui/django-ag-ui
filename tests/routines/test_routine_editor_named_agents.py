from __future__ import annotations

import json
from typing import Any

import pytest
from django.contrib.auth.models import User
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import RoutineSweep
from pydantic_ai.models.function import FunctionModel

from django_ag_ui import AGUIServer
from tests.agentapp.models import TeamAgent
from tests.agentapp.team import named_agent
from tests.routineapp.models import TeamRoutine, TeamRoutinePolicy
from tests.routineapp.people import WEEKDAYS_AT_8, FakeQueue, duty, person, request_as, routine

pytestmark = pytest.mark.django_db

_BUSY = {"error": "Its last firing has not finished yet."}
_DRAFT = {
    "name": "triage",
    "prompt": "Sort the inbox.",
    "schedule": WEEKDAYS_AT_8,
    "timezone": "Europe/Paris",
}


class _DecidingPolicy(TeamRoutinePolicy):
    """The team's policy, speaking for standing duties too: the whole team sees and writes one."""

    decides_standing_duties = True


def _call(name: str, user: Any, method: str = "get", body: Any = None, **kwargs: Any) -> Any:
    server = AGUIServer(
        ToolRegistry(),
        model=FunctionModel(lambda messages, info: None),
        id="helper",
        routine_model=TeamRoutine,
    )
    route = next(p for p in server.urls[0] if p.name == name)
    return route.callback(request_as(user, method, body), **route.default_args, **kwargs)


def _json(response: Any) -> Any:
    return json.loads(response.content)


def _listed(user: Any) -> dict[str, dict[str, Any]]:
    return {row["name"]: row for row in _json(_call("routines", user))["routines"]}


@pytest.fixture
def ann() -> User:
    """Sponsors the agent ``triage``."""
    ann = person("ann")
    named_agent("triage", ann, charter_tools=["look"])
    return ann


@pytest.fixture
def bob() -> User:
    return person("bob")


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> FakeQueue:
    fake = FakeQueue()
    monkeypatch.setattr(TeamRoutine, "sweep", RoutineSweep(queue=fake, spec_name="fire"))
    return fake


@pytest.fixture
def the_policy_decides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(TeamRoutine, "routine_policy", classmethod(lambda cls: _DecidingPolicy()))


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Whom ``thread_waits`` was asked about; it says every thread waits."""
    people: list[Any] = []

    def waits(cls: Any, thread_id: str, principal: Any) -> bool:
        people.append(principal)
        return True

    monkeypatch.setattr(TeamRoutine, "thread_waits", classmethod(waits))
    return people


def _row(kind: str, requester: User, **fields: Any) -> TeamRoutine:
    if kind == "duty":
        return duty("triage", **fields)
    return routine(requester, actor="triage" if kind == "both" else "", **fields)


@pytest.mark.parametrize("kind", ["requester", "both", "duty"])
def test_run_now_fires_as_the_owner_of_the_routines_threads(
    kind: str, ann: User, bob: User, queue: FakeQueue
) -> None:
    caller = ann if kind == "duty" else bob
    row = _row(kind, bob)
    response = _call("routine_run", caller, "post", {}, routine_id=str(row.pk))
    assert response.status_code == 202
    assert [actor for _, _, actor in queue.enqueued] == [caller]


@pytest.mark.parametrize("kind", ["requester", "both", "duty"])
@pytest.mark.parametrize(("name", "method"), [("routine_run", "post"), ("routine", "delete")])
def test_a_waiting_thread_is_asked_of_its_owner(
    kind: str, name: str, method: str, ann: User, bob: User, queue: FakeQueue, asked: list[Any]
) -> None:
    caller = ann if kind == "duty" else bob
    row = _row(kind, bob, last_run_id="run-0", last_thread_id="t0")
    queue.states["run-0"] = FiringState.FINISHED
    response = _call(name, caller, method, {}, routine_id=str(row.pk))
    assert (response.status_code, _json(response)) == (409, _BUSY)
    assert asked == [caller]


def test_a_duty_whose_agent_is_gone_waits_on_nobody_and_is_deleted(
    ann: User, queue: FakeQueue, asked: list[Any], the_policy_decides: None
) -> None:
    row = duty("retired", last_run_id="run-0", last_thread_id="t0")
    assert _call("routine", ann, "delete", routine_id=str(row.pk)).status_code == 204
    assert asked == []


@pytest.mark.parametrize(
    ("change", "error"),
    [({"enabled": False}, "disabled"), ({"charter_tools": []}, "permits no tool")],
)
def test_run_now_of_an_agent_that_may_not_act_is_a_409_with_the_reason(
    change: dict[str, Any], error: str, ann: User, queue: FakeQueue
) -> None:
    row = duty("triage")
    TeamAgent.objects.filter(handle="triage").update(**change)
    response = _call("routine_run", ann, "post", {}, routine_id=str(row.pk))
    assert response.status_code == 409
    assert error in _json(response)["error"]
    assert queue.enqueued == []


def test_the_list_names_the_actor_and_marks_a_standing_duty(ann: User) -> None:
    routine(ann, "mine")
    routine(ann, "shared", actor="triage")
    duty("triage")
    said = ("actor", "standingDuty", "canOpenThread")
    assert {name: tuple(row[key] for key in said) for name, row in _listed(ann).items()} == {
        "mine": ("", False, True),
        "shared": ("triage", False, True),
        "watch": ("triage", True, True),
    }


def test_a_duty_is_its_agents_sponsors_whatever_the_policy_answers(
    ann: User, bob: User, queue: FakeQueue
) -> None:
    row = duty("triage", "locked-watch", team="elsewhere")
    assert list(_listed(ann)) == ["locked-watch"]
    assert _listed(bob) == {}
    for name, method, body in (
        ("routine", "put", _DRAFT),
        ("routine", "patch", {"enabled": False}),
        ("routine", "delete", None),
        ("routine_run", "post", {}),
        ("routine_runs", "get", None),
    ):
        assert _call(name, bob, method, body, routine_id=str(row.pk)).status_code == 404
    assert queue.enqueued == []

    paused = _call("routine", ann, "patch", {"enabled": False}, routine_id=str(row.pk))
    assert (paused.status_code, _json(paused)["enabled"]) == (200, False)


def test_an_edit_keeps_the_actor_and_the_missing_requester(ann: User) -> None:
    row = duty("triage")
    body = {**_DRAFT, "actor": "other", "standingDuty": False}
    response = _call("routine", ann, "put", body, routine_id=str(row.pk))
    assert response.status_code == 200
    row.refresh_from_db()
    assert (row.name, row.actor, row.requester) == ("triage", "triage", None)


def test_a_policy_that_decides_duties_shows_one_to_someone_who_cannot_open_its_threads(
    ann: User, bob: User, queue: FakeQueue, the_policy_decides: None
) -> None:
    row = duty("triage")
    assert {who: _listed(who)["watch"]["canOpenThread"] for who in (ann, bob)} == {
        ann: True,
        bob: False,
    }

    changed = _call("routine", bob, "put", _DRAFT, routine_id=str(row.pk))
    assert (changed.status_code, _json(changed)["canOpenThread"]) == (200, False)

    ran = _call("routine_run", bob, "post", {}, routine_id=str(row.pk))
    assert ran.status_code == 202
    assert [actor for _, _, actor in queue.enqueued] == [ann]
    [run] = _json(_call("routine_runs", bob, routine_id=str(row.pk)))["runs"]
    assert run["threadId"] == _json(ran)["threadId"]


def test_a_policy_that_decides_duties_may_show_one_it_lets_nobody_write(
    ann: User, the_policy_decides: None
) -> None:
    row = duty("triage", "locked-watch")
    assert _listed(ann) == {}
    assert _call("routine", ann, "delete", routine_id=str(row.pk)).status_code == 403
    assert TeamRoutine.objects.filter(pk=row.pk).exists()
