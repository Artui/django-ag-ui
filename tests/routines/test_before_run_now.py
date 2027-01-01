from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django_service_specs import NotPermitted
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines import (
    RoutineFiringRefusedError,
    RoutineFiringSkippedError,
    RoutineSweep,
    due_routines,
)
from pydantic_ai.models.function import FunctionModel

from django_ag_ui import AGUIServer
from tests.routineapp.models import TeamRoutine, TeamRoutinePolicy
from tests.routineapp.people import WEEKDAYS_AT_8, FakeQueue, person, request_as, routine

pytestmark = pytest.mark.django_db

_DRAFT = {
    "name": "triage",
    "prompt": "Sort the inbox.",
    "schedule": WEEKDAYS_AT_8,
    "timezone": "Europe/Paris",
}


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> FakeQueue:
    fake = FakeQueue()
    monkeypatch.setattr(TeamRoutine, "sweep", RoutineSweep(queue=fake, spec_name="fire"))
    return fake


def _send(name: str, request: Any, **kwargs: Any) -> Any:
    model = FunctionModel(lambda messages, info: None)
    server = AGUIServer(ToolRegistry(), model=model, id="helper", routine_model=TeamRoutine)
    patterns, _, _ = server.urls
    [pattern] = [pattern for pattern in patterns if pattern.name == name]
    return pattern.callback(request, **pattern.default_args, **kwargs)


def _run_now(row: TeamRoutine) -> Any:
    request = request_as(row.requester, "post", {})
    return _send("routine_run", request, routine_id=str(row.pk))


def _hook(monkeypatch: pytest.MonkeyPatch, before_run_now: Callable[..., Any]) -> None:
    monkeypatch.setattr(TeamRoutinePolicy, "before_run_now", before_run_now, raising=False)


def _writing(raises: Exception | None = None) -> Callable[..., None]:
    """A hook that writes a row, then refuses with ``raises`` if it has one."""

    def before_run_now(self: Any, request: Any, row: Any, thread_id: str) -> None:
        TeamRoutine.objects.filter(pk=row.pk).update(prompt=f"Pressed: {thread_id}")
        if raises is not None:
            raise raises

    return before_run_now


def _stored(row: TeamRoutine) -> tuple[str, str | None, str | None]:
    row.refresh_from_db()
    return row.prompt, row.last_run_id, row.last_thread_id


def test_the_hook_gets_the_request_the_locked_routine_and_the_thread_of_the_answer(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = routine(person("ann"))
    admits = TeamRoutinePolicy.can_write
    asked: list[tuple[Any, Any, str, int]] = []

    def can_write(self: Any, request: Any, row: Any) -> bool:
        TeamRoutine.objects.filter(pk=row.pk).update(prompt="Changed since it was listed.")
        return admits(self, request, row)

    def before_run_now(self: Any, request: Any, row: Any, thread_id: str) -> str:
        asked.append((request, row, thread_id, len(queue.enqueued)))
        return "ignored"

    monkeypatch.setattr(TeamRoutinePolicy, "can_write", can_write)
    _hook(monkeypatch, before_run_now)
    request = request_as(mine.requester, "post", {})
    response = _send("routine_run", request, routine_id=str(mine.pk))
    assert response.status_code == 202
    answer = json.loads(response.content)
    assert len(asked) == 1, "the hook was not asked once"
    [(got, row, thread_id, enqueued)] = asked
    assert got is request
    assert (row.pk, row.prompt) == (mine.pk, "Changed since it was listed.")
    assert thread_id == answer["threadId"]
    assert enqueued == 0
    assert answer == {"runId": "run-1", "threadId": thread_id}
    assert [params["thread_id"] for _, params, _ in queue.enqueued] == [thread_id]


def test_what_the_hook_wrote_is_kept_with_the_firing(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = routine(person("ann"))
    _hook(monkeypatch, _writing())
    thread_id = json.loads(_run_now(mine).content)["threadId"]
    assert _stored(mine) == (f"Pressed: {thread_id}", "run-1", thread_id)


@pytest.mark.parametrize(
    ("refusal", "status"),
    [
        (RoutineFiringRefusedError("You have no runs left today."), 409),
        (RoutineFiringSkippedError("You have no runs left today."), 409),
        (PermissionDenied("You have no runs left today."), 403),
    ],
)
def test_a_hook_that_refuses_fires_and_stores_nothing(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch, refusal: Exception, status: int
) -> None:
    mine = routine(person("ann"))
    _hook(monkeypatch, _writing(refusal))
    response = _run_now(mine)
    assert response.status_code == status
    assert json.loads(response.content) == {"error": "You have no runs left today."}
    assert queue.enqueued == []
    assert _stored(mine) == ("Run standup.", None, None)


def test_a_hook_that_fails_fires_and_stores_nothing(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = routine(person("ann"))
    _hook(monkeypatch, _writing(RuntimeError("the audit table is gone")))
    with pytest.raises(RuntimeError, match="the audit table is gone"):
        _run_now(mine)
    assert queue.enqueued == []
    assert _stored(mine) == ("Run standup.", None, None)


def test_a_failed_enqueue_rolls_back_what_the_hook_wrote(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = routine(person("ann"))
    seen: list[str] = []
    write = _writing()

    def before_run_now(self: Any, request: Any, row: Any, thread_id: str) -> None:
        write(self, request, row, thread_id)
        seen.append(TeamRoutine.objects.get(pk=row.pk).prompt)

    _hook(monkeypatch, before_run_now)
    queue.refuse = NotPermitted("This routine may not fire as this user.")
    assert _run_now(mine).status_code == 403
    assert [prompt.partition(":")[0] for prompt in seen] == ["Pressed"]
    assert _stored(mine) == ("Run standup.", None, None)


@pytest.mark.parametrize(
    ("fields", "error"),
    [
        ({"name": "grounded"}, "Its principal may no longer run it."),
        ({"last_run_id": "run-0"}, "Its last firing has not finished yet."),
        ({"last_thread_id": "t0"}, "Its last firing has not finished yet."),
    ],
)
def test_the_hook_is_not_asked_once_an_earlier_check_refused(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch, fields: dict[str, str], error: str
) -> None:
    queue.states["run-0"] = FiringState.PENDING
    monkeypatch.setattr(TeamRoutine, "waiting", frozenset({"t0"}))
    mine = routine(person("ann"), **fields)
    asked: list[str] = []
    _hook(monkeypatch, lambda self, request, row, thread_id: asked.append(thread_id))
    response = _run_now(mine)
    assert (response.status_code, json.loads(response.content)) == (409, {"error": error})
    assert asked == []


def test_a_scheduled_firing_never_asks_the_hook(
    queue: FakeQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = routine(person("ann"))
    asked: list[str] = []
    _hook(monkeypatch, lambda self, request, row, thread_id: asked.append(thread_id))
    assert TeamRoutine.sweep is not None
    assert due_routines(TeamRoutine, TeamRoutine.sweep).fired == [mine.pk]
    assert len(queue.enqueued) == 1
    assert asked == []


def test_no_other_route_asks_the_hook(queue: FakeQueue, monkeypatch: pytest.MonkeyPatch) -> None:
    ann = person("ann")
    mine = routine(ann)
    asked: list[str] = []
    _hook(monkeypatch, lambda self, request, row, thread_id: asked.append(thread_id))
    item = {"routine_id": str(mine.pk)}
    sent = [
        _send("routines", request_as(ann)),
        _send("routines", request_as(ann, "post", _DRAFT)),
        _send("routine_runs", request_as(ann), **item),
        _send("routine", request_as(ann, "put", _DRAFT), **item),
        _send("routine", request_as(ann, "patch", {"enabled": True}), **item),
        _send("routine", request_as(ann, "delete"), **item),
    ]
    assert [response.status_code for response in sent] == [200, 201, 200, 200, 200, 204]
    assert asked == []


def test_an_async_hook_is_refused_at_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    async def before_run_now(self: Any, request: Any, routine: Any, thread_id: str) -> None: ...

    _hook(monkeypatch, before_run_now)
    with pytest.raises(ImproperlyConfigured, match="TeamRoutinePolicy.before_run_now is declared"):
        _send("routines", None)


def test_an_async_hook_behind_a_plain_wrapper_fires_nothing(
    monkeypatch: pytest.MonkeyPatch, queue: FakeQueue
) -> None:
    async def refusing() -> None:
        raise RoutineFiringRefusedError("You have no runs left today.")

    _hook(monkeypatch, lambda *args: refusing())
    row = routine(person("ana"))
    with pytest.raises(ImproperlyConfigured, match="before_run_now returned a coroutine"):
        _run_now(row)

    assert queue.enqueued == []
