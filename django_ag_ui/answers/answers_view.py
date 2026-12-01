from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any, cast

from ag_ui.core import Context, RunAgentInput, UserMessage
from asgiref.sync import markcoroutinefunction, sync_to_async
from django.http import HttpRequest, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.persistence.utils import owner_id_for
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize, auth_error_response

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.answers.answer_key import answer_key
from django_ag_ui.answers.types.answer_skill import AnswerSkill
from django_ag_ui.answers.types.answer_subject import AnswerSubject
from django_ag_ui.resolve_csrf_exempt import resolve_csrf_exempt
from django_ag_ui.warn_if_csrf_unstated import warn_if_csrf_unstated


class AnswersView:
    """``answers/<skill>/``: GET reads the current answer, POST returns it or runs it."""

    def __init__(
        self,
        skills: Mapping[str, AnswerSkill],
        view: DjangoAGUIView,
        run_store: RunStore,
        conversation_store: ConversationStore,
        *,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        self._skills = skills
        self._view = view
        self._runs = run_store
        self._conversations = conversation_store
        self._get_user = get_user
        self._authorize_predicate = authorize
        warn_if_csrf_unstated(csrf_exempt, get_user)
        self.csrf_exempt = resolve_csrf_exempt(csrf_exempt)
        markcoroutinefunction(cast("Any", self))

    async def __call__(self, request: HttpRequest, skill: str) -> HttpResponseBase:
        deny = await aauthorize(
            request,
            get_user=self._get_user,
            require_authenticated=True,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        if request.method == "POST":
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
        subject = await sync_to_async(answer_skill.subject, thread_sensitive=True)(
            request, subject_id
        )
        if subject is None:
            return _not_found()
        owner_id = owner_id_for(request)
        assert owner_id is not None
        key = answer_key(
            owner_id, answer_skill.name, answer_skill.revision, subject_id, subject.version
        )
        state = await self._runs.get(key, request=request)
        running = state is not None and state.status is ThreadRunStatus.RUNNING
        if request.method == "GET":
            if running:
                return _body(key, "running", "", None)
            return await self._stored(request, key, state) or _not_found()
        if running:
            body = {"error": "the answer is being generated", "thread_id": key}
            return JsonResponse(body, status=409)
        if not regenerate:
            stored = await self._stored(request, key, state)
            if stored is not None:
                return stored
        await self._conversations.delete(key, request=request)
        return await self._view.serve(request, _run_input(key, answer_skill, subject))

    async def _stored(
        self, request: HttpRequest, key: str, state: ThreadRunState | None
    ) -> JsonResponse | None:
        if state is None or state.status is not ThreadRunStatus.IDLE:
            return None
        conversation = await self._conversations.load(key, request=request)
        text = None if conversation is None else _last_answer(conversation.messages)
        if text is None:
            return None
        assert state.last_run_id is not None
        entries = await self._runs.read(state.last_run_id, request=request)
        generated_at = entries[-1].created_at.isoformat() if entries else None
        return _body(key, "done", text, generated_at)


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


def _last_answer(messages: list[Any]) -> str | None:
    for message in reversed(messages):
        content = message.get("content")
        if message.get("role") == "assistant" and isinstance(content, str) and content:
            return content
    return None


def _run_input(key: str, skill: AnswerSkill, subject: AnswerSubject) -> RunAgentInput:
    context = (
        [] if subject.context is None else [Context(description=skill.name, value=subject.context)]
    )
    return RunAgentInput(
        thread_id=key,
        run_id=uuid.uuid4().hex,
        state={},
        messages=[
            UserMessage(id=uuid.uuid4().hex, role="user", content=skill.prompt_for(subject.label))
        ],
        tools=[],
        context=context,
        forwarded_props={},
    )


def _body(key: str, status: str, text: str, generated_at: str | None) -> JsonResponse:
    return JsonResponse(
        {"thread_id": key, "status": status, "text": text, "generated_at": generated_at}
    )


def _not_found() -> JsonResponse:
    return JsonResponse({"error": "no such answer"}, status=404)


__all__ = ["AnswersView"]
