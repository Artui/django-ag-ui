from __future__ import annotations

import inspect
import json
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from asgiref.sync import async_to_sync
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.db import transaction
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_service_specs import NotPermitted
from django_spec_agents import ToolGuard
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.routines import (
    AbstractRoutine,
    InvalidRoutineError,
    PreapprovedTool,
    RoutineDraft,
    RoutineFiringRefusedError,
    RoutineSweep,
    authorize_firing,
    create_routine,
    list_routines,
    may_write_routine,
    parse_schedule,
    pause_routine,
    pin_preapproved_tools,
    update_routine,
)
from django_spec_agents.utils import AuthorizePredicate, GetUser, auth_error_response, authorize
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.agent.utils import is_async_hook

_WRITES = frozenset({"POST", "PUT", "PATCH"})
_FIRED_FIELDS = ["last_run_id", "last_thread_id"]
_RUN_ENDS = frozenset({"run_completed", "run_failed"})
_NOT_AN_OBJECT = "The request body must be a JSON object."
_WIRE_KEY = {"agent_id": "agentId", "preapproved_tools": "preapprovedTools"}


class _Refused(Exception):
    """A write the editor refuses before the runtime sees it, with its status and body."""

    def __init__(self, status: int, body: dict[str, Any]) -> None:
        super().__init__(body["error"])
        self.status = status
        self.body = body


class RoutineEditorView:
    """The routines editor of one agent mount, over the routine model's ``RoutinePolicy``.

    Mounted by [`AGUIServer`][django_ag_ui.AGUIServer] with ``routine_model=`` at
    ``routines/`` and below. It serves the routines whose ``agent_id`` is the mount's ``id``, that
    django-spec-agents' ``list_routines`` gives the caller and ``may_write_routine`` admits: those
    they are the ``requester`` of and ``can_write`` admits, and the standing duties, which have no
    requester, of the agents they sponsor, or that a policy with ``decides_standing_duties``
    shows them and lets them write. Every write goes through django-spec-agents' own functions,
    so the name, size, count, schedule and policy rules are the authoring tools' rules:

    - ``GET    routines/``            → ``{"routines": [...], "grantable": [...],
      "canDelete": true}``;
    - ``POST   routines/``            → create from a whole routine (``201``);
    - ``PUT    routines/<id>/``       → replace it, ``enabled`` included;
    - ``PATCH  routines/<id>/``       → ``{"enabled": false}`` pauses it, ``true`` resumes it;
    - ``DELETE routines/<id>/``       → delete it, keeping its conversations (``204``);
    - ``POST   routines/<id>/run/``   → fire it now on its sweep's queue (``202``);
    - ``GET    routines/<id>/runs/``  → ``{"runs": [...]}``, its firings, newest first.

    A write is ``{"name", "prompt", "schedule", "timezone", "preapprovedTools",
    "enabled", "confirmDestructive"}``; the agent is always the mount's. ``grantable`` lists
    ``{"name", "destructive"}`` for each server tool a routine may be granted. A grant that
    holds a destructive tool is refused with a ``409`` naming it under ``"destructive"`` unless
    ``confirmDestructive`` names it too: the editor's form of the routine's approval card.

    Each routine carries its ``actor``, the handle of the named agent it runs as or ``""``,
    ``standingDuty``, and ``canOpenThread``: whether its firings' threads are the caller's. A
    write changes neither the actor nor the requester.

    An ``<id>`` outside that set is a ``404``, whichever rule left it out, except that a
    ``DELETE`` of a routine the caller sees and may not write is a ``403``. A broken rule is
    a ``400``, a refused write a ``403``, and a firing that cannot start now, or a delete while
    the last firing is pending or waits on a person, a ``409``, each ``{"error": "..."}``. A
    ``400`` adds ``field``, ``code`` and ``params`` where the ``InvalidRoutineError`` has them.

    A policy may have a ``before_run_now(request, routine, thread_id)``. ``run/`` calls it with the
    locked row in the transaction of the firing, once every check has passed and before the
    enqueue. A ``RoutineFiringRefusedError`` it raises is the ``409``. It is never awaited, so an
    ``async def`` is refused.

    ``runs/`` lists ``{"runId", "threadId", "state", "outcome", "startedAt", "finishedAt"}``
    for each firing, newest first: the one the routine records, with its id, its queue's
    ``state`` (left out when the queue cannot say) and, once finished, the ``outcome`` of a queue
    that has an ``outcome`` method, then each earlier thread among the caller's newest
    ``thread_list_limit`` in ``conversation_store`` whose ``routine_id`` names this routine,
    without any of these. ``startedAt`` is when the first run ``step_store`` holds in the thread
    started, and ``finishedAt`` when that run ended, for the newest firing only; a time the
    store does not hold, and every time without a ``step_store``, is ``null``.

    CSRF and authentication are the skill editor's: an unstated ``csrf_exempt`` is ``False``,
    and a write with a body must be ``application/json`` (else ``415``).
    """

    def __init__(
        self,
        model: type[AbstractRoutine],
        *,
        agent_id: str,
        guard: ToolGuard,
        tool_defs: Callable[[HttpRequest], list[ToolDefinition]],
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
        conversation_store: ConversationStore | None = None,
        thread_list_limit: int | None = None,
        step_store: Callable[[HttpRequest], Any] | None = None,
    ) -> None:
        policy = model.routine_policy()
        assert policy is not None
        if is_async_hook(getattr(policy, "before_run_now", None)):
            raise ImproperlyConfigured(
                f"{type(policy).__name__}.before_run_now is declared 'async def', but run now "
                "calls it synchronously, so its refusal would be lost; declare it 'def'."
            )
        self._model = model
        self._policy = policy
        self._agent_id = agent_id
        self._guard = guard
        self._tool_defs = tool_defs
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = csrf_exempt is True
        self._conversations = conversation_store or NullConversationStore()
        self._thread_list_limit = thread_list_limit
        self._step_store = step_store

    def __call__(
        self, request: HttpRequest, routine_id: str | None = None, action: str | None = None
    ) -> HttpResponseBase:
        deny = authorize(
            request,
            get_user=self._get_user,
            require_authenticated=self._require_authenticated,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        if request.method in _WRITES and request.content_type != "application/json":
            return JsonResponse({"error": "a write must be application/json"}, status=415)
        try:
            if routine_id is None:
                return self._collection(request)
            return self._item(request, routine_id, action)
        except _Refused as refused:
            return JsonResponse(refused.body, status=refused.status)
        except InvalidRoutineError as error:
            return JsonResponse(_invalid(error), status=400)
        except (PermissionDenied, NotPermitted) as error:
            return JsonResponse({"error": str(error)}, status=403)

    def _collection(self, request: HttpRequest) -> HttpResponseBase:
        if request.method == "GET":
            own = self._own(request)
            routines = [_routine_entry(row, request) for row, writable in own if writable]
            grantable = [
                {"name": tool_def.name, "destructive": self._guard.requires_approval(tool_def)}
                for tool_def in self._tool_defs(request)
            ]
            return JsonResponse({"routines": routines, "grantable": grantable, "canDelete": True})
        if request.method == "POST":
            body = _body(request)
            draft = self._draft(body)
            defs = self._tool_defs(request)
            fresh = pin_preapproved_tools(self._guard, defs, draft.preapproved_tools)
            _require_confirmed(fresh, body)
            routine = create_routine(
                self._policy, request, draft, guard=self._guard, tool_defs=defs
            )
            return JsonResponse(_routine_entry(routine, request), status=201)
        return HttpResponseNotAllowed(["GET", "POST"])

    def _item(self, request: HttpRequest, routine_id: str, action: str | None) -> HttpResponseBase:
        own = self._own(request)
        routine, writable = next((o for o in own if str(o[0].pk) == routine_id), (None, False))
        deleting = action is None and request.method == "DELETE"
        if routine is None or not (writable or deleting):
            return JsonResponse({"error": "not found"}, status=404)
        if deleting:
            return self._delete(routine, writable)
        if action == "run":
            return self._run_now(request, routine)
        if action == "runs":
            return self._runs(request, routine)
        if request.method == "PUT":
            return JsonResponse(_routine_entry(self._replace(request, routine), request))
        if request.method == "PATCH":
            return JsonResponse(_routine_entry(self._toggle(request, routine), request))
        return HttpResponseNotAllowed(["PUT", "PATCH", "DELETE"])

    def _delete(self, routine: AbstractRoutine, writable: bool) -> HttpResponseBase:
        if not writable:
            raise _Refused(403, {"error": f"You may not delete the routine {routine.name!r}."})
        with transaction.atomic():
            locked = self._locked(routine)
            if locked is None:
                return JsonResponse({"error": "not found"}, status=404)
            self._require_idle(self._model.routine_sweep(), locked)
            locked.delete()
        return HttpResponse(status=204)

    def _locked(self, routine: AbstractRoutine) -> AbstractRoutine | None:
        """The row as stored now, locked against the sweep and a second click."""
        return self._model._default_manager.select_for_update().filter(pk=routine.pk).first()

    def _replace(self, request: HttpRequest, routine: AbstractRoutine) -> AbstractRoutine:
        body = _body(request)
        draft = self._draft(body)
        defs = _with_held(self._tool_defs(request), routine)
        fresh = pin_preapproved_tools(self._guard, defs, draft.preapproved_tools)
        held = {tool.name: tool for tool in routine.get_preapproved_tools()}
        _require_confirmed([held.get(tool.name, tool) for tool in fresh], body)
        return update_routine(
            self._policy, request, routine, draft, guard=self._guard, tool_defs=defs
        )

    def _toggle(self, request: HttpRequest, routine: AbstractRoutine) -> AbstractRoutine:
        enabled = _body(request).get("enabled")
        if not isinstance(enabled, bool):
            raise InvalidRoutineError(
                "PATCH takes {'enabled': true} or {'enabled': false}.",
                field="enabled",
                code="enabled_malformed",
            )
        if not enabled:
            return pause_routine(self._policy, request, routine)
        draft = RoutineDraft(
            name=routine.name,
            agent_id=routine.agent_id,
            prompt=routine.prompt,
            schedule=routine.get_schedule(),
            timezone=routine.timezone,
            preapproved_tools=tuple(tool.name for tool in routine.get_preapproved_tools()),
            enabled=True,
        )
        return update_routine(
            self._policy,
            request,
            routine,
            draft,
            guard=self._guard,
            tool_defs=_with_held(self._tool_defs(request), routine),
        )

    def _run_now(self, request: HttpRequest, routine: AbstractRoutine) -> HttpResponseBase:
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        sweep = self._model.routine_sweep()
        if sweep is None:
            raise _Refused(409, {"error": "This routine model has no sweep to fire it on."})
        thread_id = uuid.uuid4().hex
        with transaction.atomic():
            locked = self._locked(routine)
            if locked is None:
                return JsonResponse({"error": "not found"}, status=404)
            self._require_idle(sweep, locked)
            try:
                owner = authorize_firing(self._policy, locked)
                before_run_now = getattr(self._policy, "before_run_now", None)
                if callable(before_run_now):
                    _refuse_coroutine(before_run_now(request, locked, thread_id))
            except RoutineFiringRefusedError as refused:
                raise _Refused(409, {"error": str(refused)}) from refused
            params = {"routine_id": locked.pk, "thread_id": thread_id}
            run_id = sweep.queue.enqueue(sweep.spec_name, params, actor=owner)
            locked.last_run_id, locked.last_thread_id = run_id, thread_id
            locked.save(update_fields=_FIRED_FIELDS)
        return JsonResponse({"runId": run_id, "threadId": thread_id}, status=202)

    def _require_idle(self, sweep: RoutineSweep | None, routine: AbstractRoutine) -> None:
        """Refuse while a firing is unfinished: test_a_delete_waits_*, ..._no_sweep_is_deleted."""
        last = routine.last_run_id
        pending = (
            sweep is not None
            and last is not None
            and sweep.queue.state(last) is FiringState.PENDING
        )
        if pending or self._waits(routine):
            raise _Refused(409, {"error": "Its last firing has not finished yet."})

    def _waits(self, routine: AbstractRoutine) -> bool:
        """Whether the last firing's thread waits on its owner; one with no owner waits on none."""
        thread_id = routine.last_thread_id
        if thread_id is None or (owner := routine.thread_owner()) is None:
            return False
        return self._model.thread_waits(thread_id, owner)

    def _runs(self, request: HttpRequest, routine: AbstractRoutine) -> HttpResponseBase:
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        last = self._last_firing(routine)
        shown = {run["threadId"] for run in last}
        listed = async_to_sync(self._conversations.list)(
            request=request, limit=self._thread_list_limit
        )
        # Each conjunct: test_runs_list_each_firing_of_the_routine_newest_first.
        earlier = [
            {"threadId": meta.thread_id}
            for meta in listed
            if meta.routine_id == str(routine.pk) and meta.thread_id not in shown
        ]
        listing = [*last, *earlier]
        started, finished = async_to_sync(self._run_times)(
            request, [run["threadId"] for run in listing], routine.last_thread_id
        )
        runs = [
            {
                **run,
                "startedAt": _iso(started.get(run["threadId"])),
                "finishedAt": _iso(finished) if run in last else None,
            }
            for run in listing
        ]
        return JsonResponse({"runs": runs})

    def _last_firing(self, routine: AbstractRoutine) -> list[dict[str, Any]]:
        """The firing the routine records, with what its queue says; it may have no thread yet."""
        if routine.last_run_id is None:
            return []
        run = {"runId": routine.last_run_id, "threadId": routine.last_thread_id}
        sweep = self._model.routine_sweep()
        state = None if sweep is None else sweep.queue.state(routine.last_run_id)
        if sweep is None or state is None:
            return [run]
        return [{**run, "state": str(state), **self._outcome(sweep, state, routine)}]

    def _outcome(
        self, sweep: RoutineSweep, state: FiringState, routine: AbstractRoutine
    ) -> dict[str, str]:
        """How the last firing ended, where its queue can tell; an answered one waits no more."""
        ask = getattr(sweep.queue, "outcome", None)
        if state != FiringState.FINISHED or not callable(ask):
            return {}
        outcome = ask(routine.last_run_id)
        if outcome is None or (outcome == RunOutcome.WAITING and not self._waits(routine)):
            return {}
        return {"outcome": str(outcome)}

    async def _run_times(
        self, request: HttpRequest, threads: list[str | None], latest: str | None
    ) -> tuple[dict[str, datetime], datetime | None]:
        """When each of ``threads``' first run, its firing, started, and ``latest``'s ended."""
        if self._step_store is None:
            return {}, None
        store = self._step_store(request)
        firings: dict[str, Any] = {}
        for record in await _runs_of(store, [thread for thread in threads if thread is not None]):
            if record.conversation_id is not None:
                firings.setdefault(record.conversation_id, record)
        started = {thread_id: record.started_at for thread_id, record in firings.items()}
        if latest not in firings:
            return started, None
        events = await store.list_events(run_id=firings[latest].run_id)
        return started, next((e.timestamp for e in events if e.kind in _RUN_ENDS), None)

    def _own(self, request: HttpRequest) -> list[tuple[AbstractRoutine, bool]]:
        """The caller's routines and duties on this mount, each with whether they may write it."""
        return [
            (routine, may_write_routine(self._policy, request, routine))
            for routine in list_routines(self._policy, request)
            if routine.agent_id == self._agent_id
        ]

    def _draft(self, body: dict[str, Any]) -> RoutineDraft:
        fields: dict[str, Any] = {}
        for key in ("name", "prompt", "timezone"):
            if not isinstance(body.get(key), str):
                raise InvalidRoutineError(
                    f"A routine needs {key!r} as a string.", field=key, code=f"{key}_malformed"
                )
            fields[key] = body[key]
        enabled = body.get("enabled", True)
        if not isinstance(enabled, bool):
            raise InvalidRoutineError(
                "'enabled' must be true or false.", field="enabled", code="enabled_malformed"
            )
        return RoutineDraft(
            agent_id=self._agent_id,
            schedule=parse_schedule(body.get("schedule")),
            preapproved_tools=_names(body, "preapprovedTools"),
            enabled=enabled,
            **fields,
        )


async def _runs_of(store: Any, threads: list[str]) -> list[Any]:
    """The runs of ``threads``, or all where a read by thread may itself read every run."""
    if not callable(getattr(store, "list_newest_runs", None)):
        return await store.list_runs()
    return [run for thread in threads for run in await store.list_runs(conversation_id=thread)]


def _refuse_coroutine(returned: object) -> None:
    """``is_async_hook`` misses one behind a wrapper: test_an_async_hook_behind_a_plain_*."""
    if inspect.iscoroutine(returned):
        returned.close()
        raise ImproperlyConfigured(
            "before_run_now returned a coroutine, which run now never awaits, so its refusal "
            "would be lost; declare it 'def'."
        )


def _require_confirmed(
    grant: list[PreapprovedTool] | tuple[PreapprovedTool, ...], body: Any
) -> None:
    """Refuse a grant holding a destructive tool that ``confirmDestructive`` does not name."""
    confirmed = set(_names(body, "confirmDestructive"))
    missing = [tool.name for tool in grant if tool.destructive and tool.name not in confirmed]
    if missing:
        raise _Refused(
            409,
            {
                "error": f"Granting {', '.join(missing)} lets each firing run a destructive "
                "tool unasked: name it in confirmDestructive to grant it.",
                "destructive": missing,
            },
        )


def _with_held(defs: list[ToolDefinition], routine: AbstractRoutine) -> list[ToolDefinition]:
    """A held grant the editor cannot list stays grantable; ``pin_grant`` keeps its flag."""
    offered = {tool_def.name for tool_def in defs}
    held = [t.name for t in routine.get_preapproved_tools() if t.name not in offered]
    return [*defs, *(ToolDefinition(name=name) for name in held)]


def _opens_thread(routine: AbstractRoutine, request: HttpRequest) -> bool:
    """Whether the caller owns the routine's threads; a duty's are its agent's sponsor's."""
    owner_id = routine.requester_id
    if owner_id is None:
        owner_id = getattr(routine.thread_owner(), "pk", None)
    return owner_id == request.user.pk


def _routine_entry(routine: AbstractRoutine, request: HttpRequest) -> dict[str, Any]:
    """A routine as the editor sends it, its grant with each tool's pinned destructive flag."""
    return {
        "id": str(routine.pk),
        "name": routine.name,
        "agentId": routine.agent_id,
        "prompt": routine.prompt,
        "schedule": routine.schedule,
        "timezone": routine.timezone,
        "enabled": routine.enabled,
        "pausedReason": routine.paused_reason,
        "nextFireAt": _iso(routine.next_fire_at),
        "preapprovedTools": [
            {"name": tool.name, "destructive": tool.destructive}
            for tool in routine.get_preapproved_tools()
        ],
        "lastRunId": routine.last_run_id,
        "lastThreadId": routine.last_thread_id,
        "actor": routine.actor,
        "standingDuty": routine.requester_id is None,
        "canOpenThread": _opens_thread(routine, request),
    }


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def _names(body: dict[str, Any], key: str) -> tuple[str, ...]:
    value = body.get(key, [])
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise InvalidRoutineError(
            f"{key!r} must be a list of tool names.", field=key, code="tool_names_malformed"
        )
    return tuple(value)


def _invalid(error: InvalidRoutineError) -> dict[str, Any]:
    """The refusal's body: its message, and each of field, code and params the error has."""
    body: dict[str, Any] = {"error": str(error)}
    if error.field is not None:
        body["field"] = _WIRE_KEY.get(error.field, error.field)
    if error.code is not None:
        body["code"] = error.code
    if error.params:
        body["params"] = error.params
    return body


def _body(request: HttpRequest) -> dict[str, Any]:
    try:
        body = json.loads(request.body)
    except (ValueError, TypeError, RecursionError) as error:
        raise InvalidRoutineError(_NOT_AN_OBJECT, code="body_malformed") from error
    if not isinstance(body, dict):
        raise InvalidRoutineError(_NOT_AN_OBJECT, code="body_malformed")
    return body


__all__ = ["RoutineEditorView"]
