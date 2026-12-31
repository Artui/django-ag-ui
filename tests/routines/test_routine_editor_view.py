from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.db import connection, transaction
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django_service_specs import NotPermitted
from django_spec_agents import ToolGuard, ToolGuardConfig
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRun
from django_spec_agents.headless.types.firing_queue import FiringQueue
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.headless.types.outcome_firing_queue import OutcomeFiringQueue
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import (
    MAX_ROUTINE_NAME_LENGTH,
    MAX_ROUTINES_PER_USER,
    InvalidRoutineError,
    RoutineSweep,
    due_routines,
)
from jsonschema import Draft202012Validator, ValidationError
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai_harness.step_persistence import RunRecord, StepEvent

from django_ag_ui import AGUIServer, ScopedStepStore
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.routines.routine_editor_view import RoutineEditorView
from tests.agentapp.team import named_agent
from tests.routineapp.models import TeamRoutine, TeamRoutinePolicy
from tests.routineapp.people import (
    WEEKDAYS_AT_8,
    FakeOutcomeQueue,
    FakeQueue,
    duty,
    person,
    request_as,
    routine,
)
from tests.rows_read import rows_read
from tests.unlimited_store import UnlimitedStore

pytestmark = pytest.mark.django_db

_IDLE = FunctionModel(lambda messages, info: None)
_BUSY = "Its last firing has not finished yet."
_DRAFT = {
    "name": "triage",
    "prompt": "Sort the inbox.",
    "schedule": WEEKDAYS_AT_8,
    "timezone": "Europe/Paris",
}


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry)
    def look(query: str) -> str:
        return query

    @tool(registry, destructive=True)
    def drop_table(name: str) -> str:
        return name

    return registry


def _routes(**options: Any) -> dict[str, Any]:
    options.setdefault("id", "helper")
    server = AGUIServer(_registry(), model=_IDLE, routine_model=TeamRoutine, **options)
    patterns, _, _ = server.urls
    return {pattern.name: (pattern.callback, pattern.default_args) for pattern in patterns}


def _call(name: str, user: Any, method: str = "get", body: Any = None, **kwargs: Any) -> Any:
    view, defaults = _routes()[name]
    return view(request_as(user, method, body), **defaults, **kwargs)


def _json(response: Any) -> Any:
    return json.loads(response.content)


_SCHEMA = json.loads(
    (Path(__file__).parent.parent / "fixtures/contract/routines.schema.json").read_text()
)


def _valid(definition: str, response: Any) -> Any:
    """The body, once the contract's own schema accepts it."""
    body = _json(response)
    schema = {"$ref": f"#/$defs/{definition}", "$defs": _SCHEMA["$defs"]}
    Draft202012Validator(schema).validate(body)
    return body


_UNTIMED = {"startedAt": None, "finishedAt": None}


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> FakeQueue:
    fake = FakeQueue()
    monkeypatch.setattr(TeamRoutine, "sweep", RoutineSweep(queue=fake, spec_name="fire"))
    return fake


def test_the_list_serves_the_callers_own_writable_routines_on_this_mount() -> None:
    ann, bob = person("ann"), person("bob")
    mine = routine(ann, "standup")
    routine(ann, "elsewhere", agent_id="other")
    routine(ann, "locked-report")
    routine(bob, "teammate")
    body = _json(_call("routines", ann))
    assert body["canDelete"] is True
    assert [entry["id"] for entry in body["routines"]] == [str(mine.pk)]
    assert body["routines"][0] | {"nextFireAt": None} == {
        "id": str(mine.pk),
        "name": "standup",
        "agentId": "helper",
        "prompt": "Run standup.",
        "schedule": WEEKDAYS_AT_8,
        "timezone": "Europe/Paris",
        "enabled": True,
        "pausedReason": "",
        "nextFireAt": None,
        "preapprovedTools": [],
        "lastRunId": None,
        "lastThreadId": None,
        "actor": "",
        "standingDuty": False,
        "canOpenThread": True,
    }
    assert body["grantable"] == [
        {"name": "look", "destructive": False},
        {"name": "drop_table", "destructive": True},
    ]


def test_create_runs_on_the_mounts_agent_as_the_caller() -> None:
    ann = person("ann")
    response = _call("routines", ann, "post", {**_DRAFT, "agentId": "other"})
    assert response.status_code == 201
    created = TeamRoutine.objects.get(name="triage")
    assert (created.agent_id, created.requester, created.team) == ("helper", ann, "ops")
    assert created.next_fire_at is not None
    assert _json(response)["id"] == str(created.pk)


def test_a_destructive_grant_without_its_confirmation_is_refused_and_nothing_is_saved() -> None:
    ann = person("ann")
    body = {**_DRAFT, "preapprovedTools": ["look", "drop_table"]}
    response = _call("routines", ann, "post", body)
    assert response.status_code == 409
    assert _json(response)["destructive"] == ["drop_table"]
    assert not TeamRoutine.objects.exists()


def test_a_destructive_grant_confirmed_by_name_is_saved_with_its_flag() -> None:
    ann = person("ann")
    body = {**_DRAFT, "preapprovedTools": ["look", "drop_table"]}
    response = _call("routines", ann, "post", {**body, "confirmDestructive": ["drop_table"]})
    assert response.status_code == 201
    assert _json(response)["preapprovedTools"] == [
        {"name": "look", "destructive": False},
        {"name": "drop_table", "destructive": True},
    ]


def test_an_update_keeping_a_destructive_grant_names_it_again() -> None:
    ann = person("ann")
    mine = routine(ann, preapproved_tools=[{"name": "drop_table", "destructive": True}])
    body = {**_DRAFT, "preapprovedTools": ["drop_table"]}
    refused = _call("routine", ann, "put", body, routine_id=str(mine.pk))
    assert refused.status_code == 409
    mine.refresh_from_db()
    assert mine.name == "standup"
    confirmed = {**body, "confirmDestructive": ["drop_table"]}
    assert _call("routine", ann, "put", confirmed, routine_id=str(mine.pk)).status_code == 200
    mine.refresh_from_db()
    assert mine.name == "triage"


def test_an_update_keeps_the_flag_pinned_when_a_tool_was_granted() -> None:
    ann = person("ann")
    mine = routine(ann, preapproved_tools=[{"name": "drop_table", "destructive": False}])
    body = {**_DRAFT, "preapprovedTools": ["drop_table"]}
    response = _call("routine", ann, "put", body, routine_id=str(mine.pk))
    assert response.status_code == 200
    assert _json(response)["preapprovedTools"] == [{"name": "drop_table", "destructive": False}]


@pytest.mark.parametrize("who", ["teammate", "locked", "other-mount", "missing"])
@pytest.mark.parametrize(
    ("name", "method", "body"),
    [
        ("routine", "put", _DRAFT),
        ("routine", "patch", {"enabled": False}),
        ("routine_run", "post", {}),
        ("routine_runs", "get", None),
    ],
)
def test_a_routine_the_caller_may_not_write_here_is_a_404(
    who: str, name: str, method: str, body: Any
) -> None:
    ann, bob = person("ann"), person("bob")
    target = {
        "teammate": lambda: routine(bob, "theirs"),
        "locked": lambda: routine(ann, "locked-report"),
        "other-mount": lambda: routine(ann, "elsewhere", agent_id="other"),
        "missing": lambda: None,
    }[who]()
    routine_id = "999" if target is None else str(target.pk)
    response = _call(name, ann, method, body, routine_id=routine_id)
    assert response.status_code == 404
    if target is not None:
        target.refresh_from_db()
        assert (target.enabled, target.last_run_id) == (True, None)


def test_patch_pauses_and_resumes_keeping_the_grant() -> None:
    ann = person("ann")
    mine = routine(ann, preapproved_tools=[{"name": "drop_table", "destructive": True}])
    paused = _call("routine", ann, "patch", {"enabled": False}, routine_id=str(mine.pk))
    assert (_json(paused)["enabled"], _json(paused)["nextFireAt"]) == (False, None)
    resumed = _json(_call("routine", ann, "patch", {"enabled": True}, routine_id=str(mine.pk)))
    assert resumed["enabled"] is True and resumed["nextFireAt"] is not None
    assert resumed["preapprovedTools"] == [{"name": "drop_table", "destructive": True}]


_OFF_CATALOG = [{"name": "wipe_disk", "destructive": True}]


def test_a_grant_held_from_a_tool_the_editor_cannot_list_still_resumes() -> None:
    ann = person("ann")
    mine = routine(ann, enabled=False, preapproved_tools=_OFF_CATALOG)
    response = _call("routine", ann, "patch", {"enabled": True}, routine_id=str(mine.pk))
    assert response.status_code == 200
    assert _json(response)["preapprovedTools"] == _OFF_CATALOG


def test_a_grant_held_from_a_tool_the_editor_cannot_list_is_kept_by_a_confirmed_put() -> None:
    ann = person("ann")
    mine = routine(ann, preapproved_tools=_OFF_CATALOG)
    body = {**_DRAFT, "preapprovedTools": ["wipe_disk"]}
    refused = _call("routine", ann, "put", body, routine_id=str(mine.pk))
    assert _json(refused)["destructive"] == ["wipe_disk"]
    confirmed = {**body, "confirmDestructive": ["wipe_disk"]}
    response = _call("routine", ann, "put", confirmed, routine_id=str(mine.pk))
    assert response.status_code == 200
    assert _json(response)["preapprovedTools"] == _OFF_CATALOG


def test_a_put_adding_a_tool_the_mount_does_not_offer_is_a_400() -> None:
    ann = person("ann")
    mine = routine(ann, preapproved_tools=_OFF_CATALOG)
    body = {**_DRAFT, "preapprovedTools": ["wipe_disk", "format_disk"]}
    response = _call("routine", ann, "put", body, routine_id=str(mine.pk))
    assert response.status_code == 400
    assert "format_disk" in _valid("error", response)["error"]


def test_run_now_enqueues_a_firing_into_a_fresh_thread(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann)
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 202
    body = _json(response)
    [(spec, params, actor)] = queue.enqueued
    assert (spec, params, actor) == (
        "fire",
        {"routine_id": mine.pk, "thread_id": body["threadId"]},
        ann,
    )
    mine.refresh_from_db()
    assert (mine.last_run_id, mine.last_thread_id) == (body["runId"], body["threadId"])
    runs = _json(_call("routine_runs", ann, routine_id=str(mine.pk)))
    assert runs == {"runs": [{"runId": "run-1", "threadId": body["threadId"], **_UNTIMED}]}
    queue.states["run-1"] = FiringState.FINISHED
    runs = _json(_call("routine_runs", ann, routine_id=str(mine.pk)))
    assert runs["runs"][0]["state"] == "finished"


def test_run_now_waits_for_a_pending_firing(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0")
    queue.states["run-0"] = FiringState.PENDING
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 409
    assert _json(response) == {"error": _BUSY}
    assert queue.enqueued == []


def test_run_now_waits_for_a_thread_still_waiting_on_a_person(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0", last_thread_id="t0")
    queue.states["run-0"] = FiringState.FINISHED
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset({"t0"}))
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 409
    assert _json(response) == {"error": _BUSY}
    assert queue.enqueued == []


def test_run_now_fires_after_a_finished_firing_whose_thread_is_done(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0", last_thread_id="t0")
    queue.states["run-0"] = FiringState.FINISHED
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 202


def test_run_now_fires_a_paused_routine_once_and_it_stays_paused(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, enabled=False)
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 202
    assert len(queue.enqueued) == 1
    mine.refresh_from_db()
    assert mine.enabled is False


def _change_after_listing(monkeypatch: pytest.MonkeyPatch, pk: int, **fields: Any) -> None:
    """Make the row move after the editor read it and before it locks it, as a second click does."""
    policy = type(TeamRoutine.routine_policy())
    admits = policy.can_write

    def can_write(self: Any, request: Any, row: Any) -> bool:
        allowed = admits(self, request, row)
        TeamRoutine.objects.filter(pk=pk).update(**fields)
        return allowed

    monkeypatch.setattr(policy, "can_write", can_write)


@pytest.mark.parametrize(
    ("moved", "error"),
    [
        ({"last_run_id": "run-0"}, _BUSY),
        ({"last_run_id": "run-9", "last_thread_id": "t0"}, _BUSY),
        ({"name": "grounded"}, "Its principal may no longer run it."),
    ],
)
def test_run_now_checks_again_on_the_row_it_locks(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch, moved: dict[str, str], error: str
) -> None:
    ann = person("ann")
    mine = routine(ann)
    queue.states.update({"run-0": FiringState.PENDING, "run-9": FiringState.FINISHED})
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset({"t0"}))
    _change_after_listing(monkeypatch, mine.pk, **moved)
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 409
    assert _json(response) == {"error": error}
    assert queue.enqueued == []


def test_run_now_on_a_routine_deleted_after_it_was_read_is_a_404(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    ann = person("ann")
    mine = routine(ann)
    policy = type(TeamRoutine.routine_policy())
    admits = policy.can_write

    def can_write(self: Any, request: Any, row: Any) -> bool:
        allowed = admits(self, request, row)
        TeamRoutine.objects.filter(pk=row.pk).delete()
        return allowed

    monkeypatch.setattr(policy, "can_write", can_write)
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 404
    assert queue.enqueued == []


@pytest.mark.django_db(transaction=True)
def test_a_run_now_whose_save_fails_leaves_nothing_enqueued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[None] = []

    class _CommittingQueue(FakeQueue):
        def enqueue(self, spec_name: str, params: Any, *, actor: Any) -> str:
            transaction.on_commit(lambda: sent.append(None))
            return super().enqueue(spec_name, params, actor=actor)

    monkeypatch.setattr(
        TeamRoutine, "sweep", RoutineSweep(queue=_CommittingQueue(), spec_name="fire")
    )
    ann = person("ann")
    mine = routine(ann)

    def refuse_to_save(self: Any, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(TeamRoutine, "save", refuse_to_save)
    with pytest.raises(RuntimeError, match="disk full"):
        _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert sent == []


def test_run_now_refuses_a_routine_its_policy_may_not_run(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, "grounded")
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 409
    assert _json(response) == {"error": "Its principal may no longer run it."}
    assert queue.enqueued == []


def test_run_now_without_a_sweep_is_a_409_and_runs_list_the_last_firing() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0", last_thread_id="t0")
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 409
    assert _json(response) == {"error": "This routine model has no sweep to fire it on."}
    runs = _json(_call("routine_runs", ann, routine_id=str(mine.pk)))
    assert runs == {"runs": [{"runId": "run-0", "threadId": "t0", **_UNTIMED}]}


def test_run_now_reports_what_the_queue_refuses(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann)
    queue.refuse = NotPermitted("This routine may not fire as this user.")
    response = _call("routine_run", ann, "post", {}, routine_id=str(mine.pk))
    assert response.status_code == 403
    mine.refresh_from_db()
    assert mine.last_run_id is None


def _fired(user: Any, *threads: tuple[str, str | None], **options: Any) -> dict[str, Any]:
    store = DefaultConversationStore()
    for thread_id, routine_id in threads:
        conversation = Conversation(thread_id, [], routine_id=routine_id)
        async_to_sync(store.save)(conversation, request=request_as(user))
    return _routes(conversation_store=store, **options)


def test_runs_list_each_firing_of_the_routine_newest_first() -> None:
    ann = person("ann")
    mine, other = routine(ann), routine(ann, "triage")
    fired = (("t1", str(mine.pk)), ("chat", None), ("t-other", str(other.pk)))
    routes = _fired(ann, *fired, ("t2", str(mine.pk)), ("t3", str(mine.pk)))
    mine.last_run_id, mine.last_thread_id = "run-2", "t2"
    mine.save()
    view, defaults = routes["routine_runs"]
    runs = _json(view(request_as(ann), **defaults, routine_id=str(mine.pk)))
    assert runs == {
        "runs": [
            {"runId": "run-2", "threadId": "t2", **_UNTIMED},
            {"threadId": "t3", **_UNTIMED},
            {"threadId": "t1", **_UNTIMED},
        ]
    }


def test_a_firing_whose_thread_has_not_started_leads_its_runs() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-2", last_thread_id="t2")
    view, defaults = _fired(ann, ("t1", str(mine.pk)))["routine_runs"]
    runs = _json(view(request_as(ann), **defaults, routine_id=str(mine.pk)))
    assert [run["threadId"] for run in runs["runs"]] == ["t2", "t1"]


def test_runs_look_no_further_back_than_the_thread_list() -> None:
    ann = person("ann")
    mine = routine(ann)
    threads = [(f"t{n}", str(mine.pk)) for n in range(3)]
    config = build_ag_ui_config(thread_list_limit=2)
    view, defaults = _fired(ann, *threads, config=config)["routine_runs"]
    runs = _json(view(request_as(ann), **defaults, routine_id=str(mine.pk)))
    assert [run["threadId"] for run in runs["runs"]] == ["t2", "t1"]


def test_a_routine_never_fired_has_no_runs() -> None:
    ann = person("ann")
    mine = routine(ann)
    assert _json(_call("routine_runs", ann, routine_id=str(mine.pk))) == {"runs": []}


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({**_DRAFT, "name": 3}, 400),
        ({**_DRAFT, "enabled": "yes"}, 400),
        ({**_DRAFT, "schedule": {"kind": "cron"}}, 400),
        ({**_DRAFT, "preapprovedTools": "look"}, 400),
        ({**_DRAFT, "preapprovedTools": 5}, 400),
        ({**_DRAFT, "preapprovedTools": [1]}, 400),
        ({**_DRAFT, "preapprovedTools": ["nope"]}, 400),
        ({**_DRAFT, "timezone": "Mars/Base"}, 400),
        ([], 400),
    ],
)
def test_a_broken_create_is_a_400(body: Any, status: int) -> None:
    response = _call("routines", person("ann"), "post", body)
    assert response.status_code == status
    assert "error" in _valid("error", response)


_LONG = "n" * (MAX_ROUTINE_NAME_LENGTH + 1)


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (
            {"name": _LONG},
            {
                "field": "name",
                "code": "name_too_long",
                "params": {"limit": MAX_ROUTINE_NAME_LENGTH},
            },
        ),
        (
            {"preapprovedTools": ["nope"]},
            {"field": "preapprovedTools", "code": "tool_unknown", "params": {"tools": ["nope"]}},
        ),
        ({"schedule": {"kind": "cron"}}, {"field": "schedule", "code": "schedule_malformed"}),
        ({"name": 3}, {"field": "name", "code": "name_malformed"}),
        ({"prompt": None}, {"field": "prompt", "code": "prompt_malformed"}),
        ({"timezone": 1}, {"field": "timezone", "code": "timezone_malformed"}),
        ({"enabled": "yes"}, {"field": "enabled", "code": "enabled_malformed"}),
        (
            {"preapprovedTools": "look"},
            {"field": "preapprovedTools", "code": "tool_names_malformed"},
        ),
        (
            {"confirmDestructive": 1},
            {"field": "confirmDestructive", "code": "tool_names_malformed"},
        ),
    ],
)
def test_a_refusal_says_which_field_broke_which_rule(
    change: dict[str, Any], said: dict[str, Any]
) -> None:
    refused = _valid("error", _call("routines", person("ann"), "post", {**_DRAFT, **change}))
    assert refused.pop("error")
    assert refused == said


def test_a_draft_field_is_named_by_its_key_on_the_wire() -> None:
    view, defaults = _routes(id="a" * 256)["routines"]
    refused = _valid("error", view(request_as(person("ann"), "post", _DRAFT), **defaults))
    assert (refused["field"], refused["code"]) == ("agentId", "agent_too_long")


@pytest.mark.parametrize(
    ("raised", "body"),
    [
        (InvalidRoutineError("Not on a Sunday."), {"error": "Not on a Sunday."}),
        (InvalidRoutineError("No.", field="name"), {"error": "No.", "field": "name"}),
        (InvalidRoutineError("No.", code="sunday"), {"error": "No.", "code": "sunday"}),
        (InvalidRoutineError("No.", params={"day": 6}), {"error": "No.", "params": {"day": 6}}),
    ],
)
def test_a_policys_own_refusal_sends_what_it_was_given(
    monkeypatch: pytest.MonkeyPatch, raised: InvalidRoutineError, body: dict[str, Any]
) -> None:
    def refuse(self: Any, request: Any, routine: Any) -> bool:
        raise raised

    monkeypatch.setattr(TeamRoutinePolicy, "can_write", refuse)
    response = _call("routines", person("ann"), "post", _DRAFT)
    assert (response.status_code, _valid("error", response)) == (400, body)


@pytest.mark.parametrize("wrong", [{"field": 6}, {"code": 6}, {"params": [6]}])
def test_the_contract_refuses_a_400_whose_field_code_or_params_has_the_wrong_type(
    wrong: dict[str, Any],
) -> None:
    response = _call("routines", person("ann"), "post", {**_DRAFT, "name": _LONG})
    assert response.status_code == 400
    refused = _valid("error", response)
    assert refused.keys() == {"error", "field", "code", "params"}
    response.content = json.dumps({**refused, **wrong}).encode()
    with pytest.raises(ValidationError, match="is not of type"):
        _valid("error", response)


@pytest.mark.parametrize("value", [5, "look"])
def test_a_grant_that_is_not_a_list_is_a_400_naming_the_field(value: Any) -> None:
    response = _call("routines", person("ann"), "post", {**_DRAFT, "preapprovedTools": value})
    assert response.status_code == 400
    assert "'preapprovedTools' must be a list" in _valid("error", response)["error"]


def test_a_body_that_is_not_json_is_a_400() -> None:
    view, _ = _routes()["routines"]
    request = RequestFactory().post("/r/", data="{", content_type="application/json")
    request.user = person("ann")
    response = view(request)
    assert response.status_code == 400
    assert _valid("error", response) == {
        "error": "The request body must be a JSON object.",
        "code": "body_malformed",
    }


def test_a_patch_without_a_boolean_is_a_400() -> None:
    ann = person("ann")
    mine = routine(ann)
    response = _call("routine", ann, "patch", {"enabled": "no"}, routine_id=str(mine.pk))
    assert response.status_code == 400
    refused = _valid("error", response)
    assert (refused["field"], refused["code"]) == ("enabled", "enabled_malformed")


def test_a_create_the_policy_refuses_is_a_403() -> None:
    response = _call("routines", person("ann"), "post", {**_DRAFT, "name": "locked-one"})
    assert response.status_code == 403
    assert not TeamRoutine.objects.exists()


def test_a_write_that_is_not_json_is_a_415() -> None:
    view, _ = _routes()["routines"]
    request = RequestFactory().post("/r/", data="name=x", content_type="text/plain")
    request.user = person("ann")
    assert view(request).status_code == 415


def test_an_anonymous_caller_is_refused() -> None:
    assert _call("routines", AnonymousUser()).status_code == 401


@pytest.mark.parametrize(
    ("name", "method", "allowed"),
    [
        ("routines", "delete", "GET, POST"),
        ("routine", "get", "PUT, PATCH, DELETE"),
        ("routine_run", "get", "POST"),
        ("routine_run", "delete", "POST"),
        ("routine_runs", "post", "GET"),
        ("routine_runs", "delete", "GET"),
    ],
)
def test_other_methods_are_a_405(name: str, method: str, allowed: str) -> None:
    ann = person("ann")
    mine = routine(ann)
    kwargs = {} if name == "routines" else {"routine_id": str(mine.pk)}
    body = {} if method in ("post", "delete") else None
    response = _call(name, ann, method, body, **kwargs)
    assert response.status_code == 405
    assert response["Allow"] == allowed


def test_the_editor_is_csrf_checked_unless_exempted_explicitly() -> None:
    assert _routes()["routines"][0].csrf_exempt is False
    assert _routes(csrf_exempt=True)["routines"][0].csrf_exempt is True


def test_a_mount_without_routines_serves_none() -> None:
    patterns, _, _ = AGUIServer(_registry(), model=_IDLE).urls
    assert not {"routines", "routine"} & {pattern.name for pattern in patterns}


def test_routines_need_the_mounts_id() -> None:
    with pytest.raises(ImproperlyConfigured, match="needs id="):
        AGUIServer(_registry(), model=_IDLE, routine_model=TeamRoutine)


def test_routines_need_a_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(TeamRoutine, "routine_policy", classmethod(lambda cls: None))
    with pytest.raises(ImproperlyConfigured, match="no routine_policy"):
        AGUIServer(_registry(), model=_IDLE, routine_model=TeamRoutine, id="helper")


def test_routines_without_the_specs_extra_are_refused_naming_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "django_service_specs", None)
    monkeypatch.delitem(sys.modules, "django_ag_ui.routines.routine_editor_view", raising=False)
    with pytest.raises(ImportError, match=r"django-ag-ui\[specs\]") as excinfo:
        AGUIServer(_registry(), model=_IDLE, routine_model=TeamRoutine, id="helper")
    assert isinstance(excinfo.value.__cause__, ImportError)


def test_a_dotted_path_for_the_model_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="routine_model"):
        AGUIServer(_registry(), model=_IDLE, routine_model="app.models.Routine", id="helper")


def test_a_create_past_the_routine_cap_is_a_400() -> None:
    ann = person("ann")
    for index in range(MAX_ROUTINES_PER_USER):
        routine(ann, f"r{index}")
    response = _call("routines", ann, "post", _DRAFT)
    assert response.status_code == 400
    refused = _valid("error", response)
    assert "field" not in refused
    assert (refused["code"], refused["params"]) == (
        "too_many_routines",
        {"limit": MAX_ROUTINES_PER_USER},
    )
    assert TeamRoutine.objects.count() == MAX_ROUTINES_PER_USER


def test_the_guards_exempt_list_decides_what_the_editor_pins() -> None:
    config = build_ag_ui_config(tool_guard=ToolGuardConfig(exempt=frozenset({"drop_table"})))
    view, _ = _routes(config=config)["routines"]
    ann = person("ann")
    grantable = _json(view(request_as(ann)))["grantable"]
    assert {"name": "drop_table", "destructive": False} in grantable
    body = {**_DRAFT, "preapprovedTools": ["drop_table"]}
    assert view(request_as(ann, "post", body)).status_code == 201


def _delete(user: Any, routine_id: Any) -> Any:
    return _call("routine", user, "delete", routine_id=str(routine_id))


def test_the_owner_deletes_a_routine_without_a_body(queue: FakeQueue) -> None:
    ann = person("ann")
    mine, kept = routine(ann), routine(ann, "triage")
    response = _delete(ann, mine.pk)
    assert (response.status_code, response.content) == (204, b"")
    assert list(TeamRoutine.objects.all()) == [kept]
    assert _delete(ann, mine.pk).status_code == 404


@pytest.mark.parametrize("who", ["teammate", "other-mount", "missing"])
def test_deleting_a_routine_that_is_not_the_callers_here_is_a_404(who: str) -> None:
    ann, bob = person("ann"), person("bob")
    routine(bob, "theirs")
    routine(ann, "elsewhere", agent_id="other")
    name = {"teammate": "theirs", "other-mount": "elsewhere"}.get(who)
    pk = 999 if name is None else TeamRoutine.objects.get(name=name).pk
    response = _delete(ann, pk)
    assert response.status_code == 404
    _valid("error", response)
    assert TeamRoutine.objects.count() == 2


def test_deleting_an_own_routine_the_policy_refuses_is_a_403(queue: FakeQueue) -> None:
    ann = person("ann")
    locked = routine(ann, "locked-report")
    response = _delete(ann, locked.pk)
    assert response.status_code == 403
    assert "locked-report" in _valid("error", response)["error"]
    assert TeamRoutine.objects.filter(pk=locked.pk).exists()


def test_a_refused_routine_answers_404_to_a_delete_of_its_actions() -> None:
    ann = person("ann")
    locked = routine(ann, "locked-report")
    for name in ("routine_run", "routine_runs"):
        assert _call(name, ann, "delete", routine_id=str(locked.pk)).status_code == 404


def test_a_delete_waits_for_a_pending_firing(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0")
    queue.states["run-0"] = FiringState.PENDING
    response = _delete(ann, mine.pk)
    assert response.status_code == 409
    assert _valid("error", response) == {"error": _BUSY}
    assert TeamRoutine.objects.filter(pk=mine.pk).exists()


@pytest.mark.parametrize("swept", [True, False])
def test_a_delete_waits_for_a_thread_still_waiting_on_a_person(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch, swept: bool
) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0", last_thread_id="t0")
    queue.states["run-0"] = FiringState.FINISHED
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset({"t0"}))
    if not swept:
        monkeypatch.setattr(TeamRoutine, "sweep", None)
    response = _delete(ann, mine.pk)
    assert response.status_code == 409
    assert _valid("error", response) == {"error": _BUSY}
    assert TeamRoutine.objects.filter(pk=mine.pk).exists()


@pytest.mark.parametrize("state", [None, FiringState.LAPSED, FiringState.FINISHED])
def test_a_routine_whose_last_firing_ended_is_deleted(
    queue: FakeQueue, state: FiringState | None
) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0", last_thread_id="t0")
    if state is not None:
        queue.states["run-0"] = state
    assert _delete(ann, mine.pk).status_code == 204


def test_a_fired_routine_whose_model_has_no_sweep_is_deleted() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="run-0", last_thread_id="t0")
    assert _delete(ann, mine.pk).status_code == 204


def test_a_routine_that_may_not_run_is_still_deleted(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, "grounded")
    assert _delete(ann, mine.pk).status_code == 204


@pytest.mark.parametrize(
    "moved", [{"last_run_id": "run-0"}, {"last_run_id": "run-9", "last_thread_id": "t0"}]
)
def test_a_delete_checks_again_on_the_row_it_locks(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch, moved: dict[str, str]
) -> None:
    ann = person("ann")
    mine = routine(ann)
    queue.states.update({"run-0": FiringState.PENDING, "run-9": FiringState.FINISHED})
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset({"t0"}))
    _change_after_listing(monkeypatch, mine.pk, **moved)
    assert _delete(ann, mine.pk).status_code == 409
    assert TeamRoutine.objects.filter(pk=mine.pk).exists()


def test_a_delete_of_a_routine_deleted_after_it_was_read_is_a_404(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    ann = person("ann")
    mine = routine(ann)
    policy = type(TeamRoutine.routine_policy())
    admits = policy.can_write

    def can_write(self: Any, request: Any, row: Any) -> bool:
        allowed = admits(self, request, row)
        TeamRoutine.objects.filter(pk=row.pk).delete()
        return allowed

    monkeypatch.setattr(policy, "can_write", can_write)
    assert _delete(ann, mine.pk).status_code == 404


def test_a_delete_asks_the_policy_once(queue: FakeQueue, monkeypatch: pytest.MonkeyPatch) -> None:
    ann = person("ann")
    mine = routine(ann)
    asked: list[int] = []
    monkeypatch.setattr(
        type(TeamRoutine.routine_policy()),
        "can_write",
        lambda self, request, row: asked.append(row.pk) is None,
    )
    assert _delete(ann, mine.pk).status_code == 204
    assert asked == [mine.pk]


def test_a_deleted_routines_conversations_stay_and_name_no_routine() -> None:
    ann = person("ann")
    mine = routine(ann)
    routes = _fired(ann, ("t1", str(mine.pk)), ("t2", str(mine.pk)))

    def rows() -> dict[str, Any]:
        view, defaults = routes["threads"]
        body = _json(async_to_sync(view)(request_as(ann), **defaults))
        return {row["thread_id"]: row["routine"] for row in body["threads"]}

    named = {"id": str(mine.pk), "name": "standup"}
    assert rows() == {"t1": named, "t2": named}
    view, defaults = routes["routine"]
    deleted = view(request_as(ann, "delete"), **defaults, routine_id=str(mine.pk))
    assert deleted.status_code == 204
    assert rows() == {"t1": None, "t2": None}


@pytest.mark.django_db(transaction=True)
def test_a_sweep_passes_over_a_routine_deleted_after_it_was_found_due(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[int] = []

    class _CommittingQueue(FakeQueue):
        def enqueue(self, spec_name: str, params: Any, *, actor: Any) -> str:
            transaction.on_commit(lambda: sent.append(params["routine_id"]))
            return super().enqueue(spec_name, params, actor=actor)

    sweep = RoutineSweep(queue=_CommittingQueue(), spec_name="fire")
    monkeypatch.setattr(TeamRoutine, "sweep", sweep)
    ann = person("ann")
    first, doomed, last = routine(ann), routine(ann, "triage"), routine(ann, "digest")
    deleted: list[int] = []

    def can_run(self: Any, chain: Any, row: Any) -> bool:
        if row.pk == first.pk:
            deleted.append(_delete(ann, doomed.pk).status_code)
        return True

    monkeypatch.setattr(type(TeamRoutine.routine_policy()), "can_run", can_run)
    result = due_routines(TeamRoutine, sweep)
    assert deleted == [204]
    assert (result.fired, result.failed) == ([first.pk, last.pk], [doomed.pk])
    assert sent == [first.pk, last.pk]
    assert not TeamRoutine.objects.filter(pk=doomed.pk).exists()


_EIGHT = datetime(2026, 11, 23, 8, 0, tzinfo=UTC)


def _timed(step_store: Any = DefaultStepStore) -> RoutineEditorView:
    return RoutineEditorView(
        TeamRoutine,
        agent_id="helper",
        guard=ToolGuard(_registry(), config=ToolGuardConfig()),
        tool_defs=lambda request: [],
        conversation_store=DefaultConversationStore(),
        step_store=step_store,
    )


def _record_run(user: Any, run_id: str, thread_id: str | None, started: datetime) -> None:
    record = RunRecord(run_id=run_id, conversation_id=thread_id, started_at=started)
    async_to_sync(DefaultStepStore(request_as(user)).register_run)(record)


def _record_end(user: Any, run_id: str, kind: Any, at: datetime) -> None:
    event = StepEvent(run_id=run_id, kind=kind, step_index=0, timestamp=at)
    async_to_sync(DefaultStepStore(request_as(user)).append_event)(event)


def _shown(view: RoutineEditorView, user: Any, row: Any) -> list[dict[str, Any]]:
    response = view(request_as(user), routine_id=str(row.pk), action="runs")
    return _valid("runs", response)["runs"]


def test_each_run_starts_when_its_threads_first_run_did() -> None:
    ann, bob = person("ann"), person("bob")
    mine = routine(ann, last_run_id="job-3", last_thread_id="t3")
    _fired(ann, *((thread, str(mine.pk)) for thread in ("t0", "t1", "t2")))
    _record_run(ann, "r1", "t1", _EIGHT)
    _record_run(ann, "r2", "t2", _EIGHT + timedelta(days=1))
    _record_run(ann, "reply", "t1", _EIGHT + timedelta(days=2))
    _record_run(bob, "r3", "t3", _EIGHT)
    assert _shown(_timed(), ann, mine) == [
        {"runId": "job-3", "threadId": "t3", **_UNTIMED},
        {"threadId": "t2", "startedAt": "2026-11-24T08:00:00+00:00", "finishedAt": None},
        {"threadId": "t1", "startedAt": "2026-11-23T08:00:00+00:00", "finishedAt": None},
        {"threadId": "t0", **_UNTIMED},
    ]


@pytest.mark.parametrize("kind", ["run_completed", "run_failed"])
def test_the_newest_run_says_when_its_own_run_ended(kind: str) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    _fired(ann, ("t0", str(mine.pk)))
    _record_run(ann, "r0", "t0", _EIGHT - timedelta(days=1))
    _record_end(ann, "r0", kind, _EIGHT - timedelta(hours=23))
    _record_run(ann, "r1", "t1", _EIGHT)
    _record_run(ann, "reply", "t1", _EIGHT + timedelta(hours=1))
    _record_end(ann, "r1", "run_started", _EIGHT)
    [running, _] = _shown(_timed(), ann, mine)
    assert running["finishedAt"] is None
    _record_end(ann, "r1", kind, _EIGHT + timedelta(minutes=3))
    _record_end(ann, "reply", "run_completed", _EIGHT + timedelta(hours=2))
    [ended, earlier] = _shown(_timed(), ann, mine)
    assert ended["startedAt"] == "2026-11-23T08:00:00+00:00"
    assert ended["finishedAt"] == "2026-11-23T08:03:00+00:00"
    assert (earlier["threadId"], earlier["finishedAt"]) == ("t0", None)


@pytest.fixture
def telling(monkeypatch: pytest.MonkeyPatch) -> FakeOutcomeQueue:
    """The model's queue, which can say how a firing ended."""
    fake = FakeOutcomeQueue()
    monkeypatch.setattr(TeamRoutine, "sweep", RoutineSweep(queue=fake, spec_name="fire"))
    return fake


def test_the_fake_queues_have_the_shapes_of_the_real_protocols() -> None:
    assert isinstance(FakeOutcomeQueue(), OutcomeFiringQueue)
    assert not isinstance(FakeQueue(), OutcomeFiringQueue)
    assert isinstance(FakeQueue(), FiringQueue)


@pytest.mark.parametrize("outcome", [o for o in RunOutcome if o is not RunOutcome.WAITING])
def test_the_newest_run_says_how_it_ended_and_no_earlier_one_does(
    telling: FakeOutcomeQueue, outcome: RunOutcome
) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    _fired(ann, ("t0", str(mine.pk)))
    telling.states["job-1"] = FiringState.FINISHED
    telling.outcomes["job-1"] = outcome
    assert _shown(_timed(), ann, mine) == [
        {
            "runId": "job-1",
            "threadId": "t1",
            "state": "finished",
            "outcome": str(outcome),
            **_UNTIMED,
        },
        {"threadId": "t0", **_UNTIMED},
    ]


def test_the_contract_refuses_an_outcome_it_does_not_name(telling: FakeOutcomeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1")
    telling.states["job-1"] = FiringState.FINISHED
    telling.outcomes["job-1"] = cast(RunOutcome, "skipped")
    with pytest.raises(ValidationError, match="'skipped' is not one of"):
        _shown(_timed(), ann, mine)


def test_a_firing_that_failed_before_it_had_a_thread_says_so(telling: FakeOutcomeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1")
    telling.states["job-1"] = FiringState.FINISHED
    telling.outcomes["job-1"] = RunOutcome.ERROR
    [run] = _shown(_timed(), ann, mine)
    assert (run["threadId"], run["outcome"], run["startedAt"]) == (None, "error", None)


def test_a_firing_waits_only_until_its_thread_is_answered(
    telling: FakeOutcomeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    telling.states["job-1"] = FiringState.FINISHED
    telling.outcomes["job-1"] = RunOutcome.WAITING
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset({"t1"}))
    [waits] = _shown(_timed(), ann, mine)
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset())
    [answered] = _shown(_timed(), ann, mine)
    finished = {"runId": "job-1", "threadId": "t1", "state": "finished", **_UNTIMED}
    assert waits == {**finished, "outcome": "waiting"}
    assert answered == finished


def test_a_person_who_may_run_a_duty_but_not_open_its_thread_sees_how_it_ended(
    telling: FakeOutcomeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(TeamRoutinePolicy, "decides_standing_duties", True, raising=False)
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset({"t1"}))
    named_agent("triage", person("ann"), charter_tools=["look"])
    row = duty("triage", last_run_id="job-1", last_thread_id="t1")
    telling.states["job-1"] = FiringState.FINISHED
    telling.outcomes["job-1"] = RunOutcome.WAITING
    [run] = _shown(_timed(), person("bob"), row)
    assert (run["state"], run["outcome"], run["startedAt"]) == ("finished", "waiting", None)


def test_only_a_firing_that_waits_asks_whether_its_thread_does(
    telling: FakeOutcomeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    telling.states["job-1"] = FiringState.FINISHED
    telling.outcomes["job-1"] = RunOutcome.COMPLETED
    monkeypatch.setattr(TeamRoutine, "thread_waits", None)
    [run] = _shown(_timed(), ann, mine)
    assert run["outcome"] == "completed"


@pytest.mark.parametrize("state", [None, *FiringState])
def test_a_queue_that_does_not_say_how_a_firing_ended_adds_nothing(
    telling: FakeOutcomeQueue, state: FiringState | None
) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    if state is not None:
        telling.states["job-1"] = state
    known = {} if state is None else {"state": str(state)}
    expected = [{"runId": "job-1", "threadId": "t1", **known, **_UNTIMED}]
    assert _shown(_timed(), ann, mine) == expected


def test_a_queue_without_the_method_adds_nothing(queue: FakeQueue) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    queue.states["job-1"] = FiringState.FINISHED
    expected = {"runId": "job-1", "threadId": "t1", "state": "finished", **_UNTIMED}
    assert _shown(_timed(), ann, mine) == [expected]
    queue.outcome = None  # ty: ignore[unresolved-attribute]
    assert _shown(_timed(), ann, mine) == [expected]


@pytest.mark.parametrize("wrap", [lambda store: store, UnlimitedStore])
def test_a_firing_without_a_thread_takes_no_time_from_a_run_without_one(wrap: Any) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1")
    _record_run(ann, "loose", None, _EIGHT)
    view = _timed(lambda request: wrap(DefaultStepStore(request)))
    assert _shown(view, ann, mine) == [{"runId": "job-1", "threadId": None, **_UNTIMED}]


def test_the_runs_of_other_threads_cost_no_rows_and_no_queries() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-0", last_thread_id="t0")
    for n in range(2):
        _fired(ann, (f"t{n}", str(mine.pk)))
        _record_run(ann, f"r{n}", f"t{n}", _EIGHT + timedelta(days=n))
    costs = []
    for others in (range(1), range(1, 30)):
        for n in others:
            _record_run(ann, f"other-{n}", f"o{n}", _EIGHT + timedelta(hours=n))
        with CaptureQueriesContext(connection) as queries, rows_read(StoredRun) as read:
            runs = _shown(_timed(), ann, mine)
        assert None not in [run["startedAt"] for run in runs]
        costs.append((len(runs), len(read), len(queries)))
    assert costs[0][:2] == (2, 2)
    assert costs[0] == costs[1]


def test_a_firing_without_a_thread_reads_no_runs() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1")
    _record_run(ann, "other", "o1", _EIGHT)
    with rows_read(StoredRun) as read:
        assert len(_shown(_timed(), ann, mine)) == 1
    assert read == []


def test_each_run_listed_costs_one_query_more() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-0", last_thread_id="t0")
    counts = []
    for batch in (range(2), range(2, 12)):
        for n in batch:
            _fired(ann, (f"t{n}", str(mine.pk)))
            _record_run(ann, f"r{n}", f"t{n}", _EIGHT + timedelta(days=n))
        with CaptureQueriesContext(connection) as queries:
            counts.append((len(_shown(_timed(), ann, mine)), len(queries)))
    [(few, before), (many, after)] = counts
    assert (few, many, after - before) == (2, 12, 10)


@pytest.mark.parametrize("scope", [None, "ours", "theirs"])
def test_the_run_times_are_those_a_store_without_the_limited_read_gives(scope: str | None) -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    _fired(ann, ("t0", str(mine.pk)))
    shared: dict[str | None, Any] = {None: DefaultStepStore}
    for name in ("ours", "theirs"):
        shared[name] = ScopedStepStore(DefaultStepStore, scope=name)
    for hours, factory in enumerate(shared.values()):
        for n in range(2):
            at = _EIGHT + timedelta(days=n, hours=hours)
            store = factory(request_as(ann))
            for run_id, start in ((f"r{n}", at), (f"reply{n}", at + timedelta(minutes=30))):
                record = RunRecord(run_id=run_id, conversation_id=f"t{n}", started_at=start)
                async_to_sync(store.register_run)(record)
            ended = StepEvent(
                run_id=f"r{n}",
                kind="run_completed",
                step_index=0,
                timestamp=at + timedelta(minutes=5),
            )
            async_to_sync(store.append_event)(ended)
    factory = shared[scope]
    runs = _shown(_timed(factory), ann, mine)
    assert runs == _shown(_timed(lambda request: UnlimitedStore(factory(request))), ann, mine)
    hour = 8 + list(shared).index(scope)
    assert [(run["startedAt"], run["finishedAt"]) for run in runs] == [
        (f"2026-11-24T{hour:02}:00:00+00:00", f"2026-11-24T{hour:02}:05:00+00:00"),
        (f"2026-11-23T{hour:02}:00:00+00:00", None),
    ]


def test_a_store_without_the_limited_read_is_read_once() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    _fired(ann, ("t0", str(mine.pk)))
    asked: list[dict[str, Any]] = []

    class _Noting(DefaultStepStore):
        list_newest_runs = None

        async def list_runs(self, **narrowed: Any) -> list[RunRecord]:
            asked.append(narrowed)
            return await super().list_runs(**narrowed)

    _shown(_timed(_Noting), ann, mine)
    assert asked == [{}]


async def _calls_drop_table(messages: list[ModelMessage], info: AgentInfo) -> Any:
    yield {0: DeltaToolCall(name="drop_table", json_args='{"name": "t"}', tool_call_id="c1")}


@pytest.mark.django_db(transaction=True)
def test_a_firing_that_parked_ended_when_it_began_to_wait() -> None:
    ann = person("ann")
    mine = routine(ann, last_run_id="job-1", last_thread_id="t1")
    server = AGUIServer(
        _registry(),
        model=FunctionModel(stream_function=_calls_drop_table),
        id="helper",
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        step_store=DefaultStepStore,
        config=build_ag_ui_config(tool_guard=ToolGuardConfig(enabled=True), heartbeat_seconds=0),
    )
    before = datetime.now(UTC)
    stop = async_to_sync(AGUIHeadlessRunner(server).run_to_first_stop)(
        "helper", "Go.", ann, timeout=5, thread_id="t1", routine_id=str(mine.pk)
    )
    assert stop.outcome == "waiting"
    [run] = _shown(_timed(), ann, mine)
    started, ended = (datetime.fromisoformat(run[key]) for key in ("startedAt", "finishedAt"))
    assert before <= started < ended <= datetime.now(UTC)


def test_the_answers_validate_against_the_contracts_schema(queue: FakeQueue) -> None:
    ann = person("ann")
    draft = {**_DRAFT, "enabled": True, "preapprovedTools": ["look"], "confirmDestructive": []}
    routine_id = _valid("routine", _call("routines", ann, "post", draft))["id"]
    _valid("routine", _call("routine", ann, "put", draft, routine_id=routine_id))
    _valid("routine", _call("routine", ann, "patch", {"enabled": True}, routine_id=routine_id))
    listed = _valid("list", _call("routines", ann))
    assert (len(listed["routines"]), listed["canDelete"]) == (1, True)
    thread_id = _valid("ran", _call("routine_run", ann, "post", {}, routine_id=routine_id))[
        "threadId"
    ]
    view, defaults = _fired(ann, (thread_id, routine_id), ("t-old", routine_id))["routine_runs"]
    for state in (None, *FiringState):
        if state is not None:
            queue.states["run-1"] = state
        runs = _valid("runs", view(request_as(ann), **defaults, routine_id=routine_id))["runs"]
        assert [run["threadId"] for run in runs] == [thread_id, "t-old"]
        assert runs[0].get("state") == state
    drop = {**draft, "preapprovedTools": ["drop_table"]}
    refused = _call("routine", ann, "put", drop, routine_id=routine_id)
    assert _valid("error", refused)["destructive"] == ["drop_table"]


def test_a_standing_duty_whose_threads_are_not_the_callers_validates_against_the_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(TeamRoutinePolicy, "decides_standing_duties", True, raising=False)
    named_agent("triage", person("ann"), charter_tools=["look"])
    duty("triage")
    [entry] = _valid("list", _call("routines", person("bob")))["routines"]
    said = {key: entry[key] for key in ("actor", "standingDuty", "canOpenThread")}
    assert said == {"actor": "triage", "standingDuty": True, "canOpenThread": False}


def test_a_mount_reads_the_run_times_from_its_step_store() -> None:
    ann = person("ann")
    mine = routine(ann)
    fired = _fired(ann, ("t1", str(mine.pk)), step_store=DefaultStepStore)
    view, defaults = fired["routine_runs"]
    _record_run(ann, "r1", "t1", _EIGHT)

    runs = _json(view(request_as(ann), **defaults, routine_id=str(mine.pk)))["runs"]

    assert runs[0]["startedAt"] == "2026-11-23T08:00:00+00:00"
