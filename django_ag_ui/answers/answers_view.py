from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from ag_ui.core import Context, RunAgentInput, UserMessage
from asgiref.sync import markcoroutinefunction, sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.persistence.utils import owner_id_for
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize, auth_error_response

from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.events_view import EventsView
from django_ag_ui.answers.answer_conversations import AnswerConversations
from django_ag_ui.answers.answer_key import answer_key
from django_ag_ui.answers.types.answer_run import AnswerRun
from django_ag_ui.answers.types.answer_skill import AnswerSkill
from django_ag_ui.answers.types.answer_subject import AnswerSubject
from django_ag_ui.answers.types.before_run import BeforeRun
from django_ag_ui.answers.types.shared_answer_run import SharedAnswerRun
from django_ag_ui.answers.utils import sentinel, shared_requests
from django_ag_ui.constants import DETACH_PROP, SERVER_RUN_PROTOCOL
from django_ag_ui.resolve_csrf_exempt import resolve_csrf_exempt
from django_ag_ui.warn_if_csrf_unstated import warn_if_csrf_unstated


@dataclass(frozen=True)
class _Resolved:
    """The answer a request names: its key, its stores' request, subject and instructions."""

    key: str
    request: HttpRequest
    subject: AnswerSubject
    run: SharedAnswerRun | None
    instructions: str


class AnswersView:
    """``answers/<skill>/``: GET reads the current answer, POST returns it or runs it.

    ``follow`` is ``answers/<skill>/events/``, and ``cancel`` is ``answers/<skill>/cancel/``."""

    def __init__(
        self,
        skills: Mapping[str, AnswerSkill],
        view: DjangoAGUIView,
        run_store: RunStore,
        conversation_store: AnswerConversations,
        *,
        follow: EventsView,
        mount_id: str | None = None,
        shared_user: Callable[[HttpRequest], Any] | None = None,
        instructions: str = "",
        instructions_for_request: Callable[[HttpRequest], str] | None = None,
        before_run: BeforeRun | None = None,
        detach: bool = False,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        self._skills = skills
        self._view = view
        self._runs = run_store
        self._conversations = conversation_store
        self._follow = follow
        self._mount_id = mount_id
        self._shared_user = shared_user
        self._instructions = instructions
        self._instructions_for_request = instructions_for_request
        self._before_run = before_run
        self._detach = detach
        self._get_user = get_user
        self._authorize_predicate = authorize
        warn_if_csrf_unstated(csrf_exempt, get_user)
        self.csrf_exempt = resolve_csrf_exempt(csrf_exempt)
        markcoroutinefunction(cast("Any", self))

    async def __call__(
        self, request: HttpRequest, skill: str, follow: bool = False, cancel: bool = False
    ) -> HttpResponseBase:
        deny = await aauthorize(
            request,
            get_user=self._get_user,
            require_authenticated=True,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        allowed = ["GET"] if follow else ["POST"] if cancel else ["GET", "POST"]
        if request.method not in allowed:
            return HttpResponseNotAllowed(allowed)
        if request.method == "POST" and not cancel:
            throttled = await self._view.throttled(request)
            if throttled is not None:
                return throttled
        answer_skill = self._skills.get(skill)
        if answer_skill is None:
            return _not_found()
        asked = _asked(request)
        if asked is None:
            return JsonResponse({"error": "subject is required"}, status=400)
        subject_id, regenerate = asked
        resolved = await self._resolve(request, answer_skill, subject_id)
        if resolved is None:
            return _not_found()
        if follow:
            return await self._follow(resolved.request, resolved.key)
        if cancel:
            return await self._cancel(request, answer_skill, resolved)
        may_regenerate = await self._may_regenerate(request, answer_skill)
        if regenerate and not may_regenerate:
            return JsonResponse({"error": "regenerate is not allowed"}, status=403)
        key, stores = resolved.key, resolved.request
        state = await self._runs.get(key, request=stores)
        holds = state is not None and state.status is ThreadRunStatus.RUNNING
        unstored = holds and not await self._wrote(resolved, state)
        if request.method == "GET":
            if unstored:
                assert state is not None
                return _body(key, "running", None, state.active_run_id, None, False, may_regenerate)
            stored = await self._stored(resolved, state, may_regenerate)
            return stored or _not_found()
        # A run that stored its answer holds the thread a moment longer, so no other can start.
        if unstored or (holds and regenerate):
            body = {"error": "the answer is being generated", "thread_id": key}
            return JsonResponse(body, status=409)
        if not regenerate:
            stored = await self._stored(resolved, state, may_regenerate)
            if stored is not None:
                return stored
        run_input = _run_input(key, answer_skill, resolved.subject, detach=self._detach)
        if self._before_run is not None:
            refused = await sync_to_async(self._before_run, thread_sensitive=True)(
                request, answer_skill, key, run_input.run_id
            )
            if refused is not None:
                return refused
        if resolved.run is not None:
            resolved.run.attach(stores)
        body = run_input.model_dump_json(by_alias=True).encode()
        AnswerRun(
            run_input.run_id,
            instructions=resolved.instructions,
            body=body,
            skill=answer_skill,
            subject=resolved.subject,
        ).attach(stores)
        return await self._view.serve(stores, run_input)

    async def _cancel(
        self, request: HttpRequest, skill: AnswerSkill, resolved: _Resolved
    ) -> JsonResponse:
        """Record a cancel for the answer's run, until that run has stored its answer."""
        if skill.shared and not await self._may_regenerate(request, skill):
            return JsonResponse({"error": "cancel is not allowed"}, status=403)
        key, stores = resolved.key, resolved.request
        stored = await self._wrote(resolved, await self._runs.get(key, request=stores))
        if stored or not await self._runs.request_cancel(key, request=stores):
            body = {"error": "the answer has no run in progress", "thread_id": key}
            return JsonResponse(body, status=404)
        return JsonResponse({"thread_id": key, "cancel_requested": True}, status=202)

    async def _wrote(self, resolved: _Resolved, state: ThreadRunState | None) -> bool:
        """Whether the run that holds the answer's thread has already stored its answer."""
        if state is None or state.active_run_id is None:
            return False
        return await self._conversations.wrote(
            resolved.key, state.active_run_id, request=resolved.request
        )

    async def _resolve(
        self, request: HttpRequest, skill: AnswerSkill, subject_id: str
    ) -> _Resolved | None:
        """Gate on ``subject`` under the reader; a shared skill then answers as the mount."""
        subject = await sync_to_async(skill.subject, thread_sensitive=True)(request, subject_id)
        if subject is None:
            return None
        if skill.shared_subject is None:
            owner_id = owner_id_for(request)
            assert owner_id is not None
            revision, instructions = await self._instructions_for(skill, request)
            key = answer_key(owner_id, skill.name, revision, subject_id, subject.version)
            return _Resolved(key, request, subject, None, instructions)
        shared = await sync_to_async(skill.shared_subject, thread_sensitive=True)(subject_id)
        if shared is None:
            return None
        if shared.id is None:
            raise ImproperlyConfigured(f"AnswerSkill {skill.name!r} shared_subject gave no id")
        tool_user = await self._tool_user(request)
        assert self._mount_id is not None
        owner = sentinel(self._mount_id, None if self._shared_user is None else tool_user)
        stores, tool = shared_requests(request, owner, tool_user)
        revision, instructions = await self._instructions_for(skill, tool)
        key = answer_key(owner, skill.name, revision, shared.id, shared.version)
        run = SharedAnswerRun(skill.name, shared.id, key, owner_id_for(request))
        return _Resolved(key, stores, shared, run, instructions)

    async def _instructions_for(self, skill: AnswerSkill, request: HttpRequest) -> tuple[str, str]:
        """The skill's revision under this run's instructions, and the instructions the run gets."""
        if self._instructions_for_request is None:
            return skill.revision_for(self._instructions), self._instructions
        resolve = sync_to_async(self._instructions_for_request, thread_sensitive=True)
        resolved = await resolve(request)
        return skill.revision_for(self._instructions, resolved), resolved

    async def _tool_user(self, request: HttpRequest) -> Any:
        if self._shared_user is None:
            return _anonymous()
        user = await sync_to_async(self._shared_user, thread_sensitive=True)(request)
        # No person may sign in as it: test_a_shared_user_that_a_person_could_be_answers_500.
        safe = (
            user.is_active
            and not user.is_staff
            and not user.is_superuser
            and not user.has_usable_password()
        )
        if not safe:
            raise ImproperlyConfigured("shared_user must be active, not staff, with no password")
        return user

    async def _may_regenerate(self, request: HttpRequest, skill: AnswerSkill) -> bool:
        if skill.can_regenerate is None:
            return not skill.shared
        allowed = await sync_to_async(skill.can_regenerate, thread_sensitive=True)(request)
        return allowed is True

    async def _stored(
        self, resolved: _Resolved, state: ThreadRunState | None, may_regenerate: bool
    ) -> JsonResponse | None:
        if state is None or state.status is ThreadRunStatus.WAITING:
            return None
        key, request = resolved.key, resolved.request
        conversation = await self._conversations.load(key, request=request)
        answer = None if conversation is None else _last_answer(conversation.messages)
        if answer is None:
            return None
        record = await self._conversations.record(key, request=request)
        ran = None if record is None else record.run_id
        partial = record is None or not record.completed
        # A partial saved before partials were dropped: test_a_legacy_partial_stays_refused.
        if partial and ran is not None and ran == state.last_run_id and state.reason is not None:
            return None
        if record is not None and record.generated_at is not None:
            generated_at: str | None = record.generated_at
        elif (state.reason is None) if ran is None else ran == state.last_run_id:
            assert state.last_run_id is not None
            entries = await self._runs.read(state.last_run_id, request=request)
            generated_at = entries[-1].created_at.isoformat() if entries else None
        else:
            generated_at = None
        degraded = record is not None and bool(record.failed_tools)
        run_id = None if record is None else record.run_id
        return _body(key, "done", answer, run_id, generated_at, degraded, may_regenerate)


def _anonymous() -> Any:
    from django.contrib.auth.models import AnonymousUser  # noqa: PLC0415 - needs the app registry

    return AnonymousUser()


def _asked(request: HttpRequest) -> tuple[str, bool] | None:
    if request.method == "GET":
        subject = request.GET.get("subject")
        return (subject, False) if subject else None
    try:
        body = json.loads(request.body)
    except ValueError:
        return None
    subject = body.get("subject") if isinstance(body, dict) else None
    if not isinstance(subject, str) or not subject:
        return None
    return subject, body.get("regenerate") is True


def _last_answer(messages: list[Any]) -> dict[str, Any] | None:
    for message in reversed(messages):
        content = message.get("content")
        if message.get("role") == "assistant" and isinstance(content, str) and content:
            return message
    return None


def _run_input(
    key: str, skill: AnswerSkill, subject: AnswerSubject, *, detach: bool
) -> RunAgentInput:
    context = (
        [] if subject.context is None else [Context(description=skill.name, value=subject.context)]
    )
    return RunAgentInput(
        thread_id=key,
        run_id=uuid.uuid4().hex,
        protocol_version=SERVER_RUN_PROTOCOL,
        state={},
        messages=[
            UserMessage(id=uuid.uuid4().hex, role="user", content=skill.prompt_for(subject.label))
        ],
        tools=[],
        context=context,
        forwarded_props={DETACH_PROP: True} if detach else {},
    )


def _body(
    key: str,
    status: str,
    answer: dict[str, Any] | None,
    run_id: str | None,
    generated_at: str | None,
    degraded: bool,
    can_regenerate: bool,
) -> JsonResponse:
    return JsonResponse(
        {
            "thread_id": key,
            "status": status,
            "text": "" if answer is None else answer["content"],
            "run_id": run_id,
            "message_id": None if answer is None else answer.get("id"),
            "generated_at": generated_at,
            "degraded": degraded,
            "can_regenerate": can_regenerate,
        }
    )


def _not_found() -> JsonResponse:
    return JsonResponse({"error": "no such answer"}, status=404)


__all__ = ["AnswersView"]
