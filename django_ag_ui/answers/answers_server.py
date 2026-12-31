from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from django.core.checks import CheckMessage
from django.core.checks import Warning as CheckWarning
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.urls import URLPattern, path
from django_spec_agents import ToolGuard
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.utils import AuthorizePredicate, GetUser
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.tools import RunContext, ToolDefinition
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.build_client_context_toolset import TOOL_NAME as CLIENT_CONTEXT_TOOL
from django_ag_ui.agent.checked_pattern import CheckedPattern
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.events_view import EventsView
from django_ag_ui.agent.types.throttle import Throttle
from django_ag_ui.agent.utils import is_async_hook
from django_ag_ui.answers.answer_conversations import AnswerConversations
from django_ag_ui.answers.answers_view import AnswersView
from django_ag_ui.answers.failed_tool_calls import FailedToolCalls
from django_ag_ui.answers.read_only_tools import ReadOnlyTools
from django_ag_ui.answers.shared_answer_tools import SharedAnswerTools
from django_ag_ui.answers.types.answer_run import AnswerRun
from django_ag_ui.answers.types.answer_skill import AnswerSkill
from django_ag_ui.answers.types.before_run import BeforeRun
from django_ag_ui.answers.types.shared_answer_run import SharedAnswerRun
from django_ag_ui.answers.utils import sentinel, shared_deps, tool_request_for
from django_ag_ui.config.types.ag_ui_config import AGUIConfig

DEFAULT_NAMESPACE = "answers"
ANSWER_SUBJECT = "answer_subject"
SESSION_STORE_CHECK_ID = "django_ag_ui.W002"
# The session holds the request for the run, so the deps request it carries lives as long.
_DEPS_REQUEST = "_ag_ui_answer_deps_request"


class AnswersServer(AGUIServer):
    """A mount that serves one-click answers about a subject, and no free-form endpoint.

    Mount it with ``path("answers/", answers.urls)``. It serves only these routes:

    - ``answers/<skill>/``: ``GET ?subject=<id>`` answers ``200 {thread_id, status, text,
      run_id, message_id, generated_at, degraded, can_regenerate}`` for the current answer,
      ``status`` being ``"done"`` or ``"running"``, or 404. ``POST {subject, regenerate?}``
      answers the stored answer when it is current, else streams a new run's AG-UI events.
      A POST while the answer runs answers 409 with its ``thread_id``, for ``events/`` to
      follow. An answer is ``"done"`` from the moment its run stores it.
    - ``answers/<skill>/events/?subject=<id>&after=<n>``: follows the subject's current
      run, gated like ``GET``, for per-principal and shared skills alike.
    - ``answers/<skill>/cancel/``, only with ``detach=True``: ``POST {subject}``, gated like
      ``GET``, records a cancel for the answer's run and answers 202, or 404 with no run in
      progress. A shared answer's run is cancelled only by whom the skill's
      ``can_regenerate`` admits; anyone else gets 403.
    - ``threads/<id>/events/``, only with ``thread_events=True``: follows a per-principal
      answer's run by its thread id, as on an [`AGUIServer`][django_ag_ui.AGUIServer]. It
      checks the owner and never the skill's ``subject``, so it still replays an answer to a
      person who can no longer see its subject. It never serves a shared answer.

    There is no ``""`` POST, ``resume/`` or ``fork/``: the client never sends a
    ``RunAgentInput``. The server builds each run from the skill's prompt, with no
    client tools, and the run sees only read-only tools: those whose
    ``annotations.readOnlyHint`` is true, and the names in ``read_only_tools``. With
    ``TOOL_GUARD`` on, naming a tool the guard gates by name or registry flag is refused
    here; a call the guard gates otherwise fails, since no one can approve it.

    The thread id of an answer is derived on the server from the caller, the skill, the
    revision of its prompt and the run's instructions, the subject id and the subject's
    version, so each user has their own answers and a changed version, prompt or
    instructions is a new answer. ``regenerate`` runs it again; only a run that completes
    replaces the stored answer, and a first run that does not stores none. ``throttle``
    applies to every POST that may start a paid run, and runs before the subject
    resolves. ``before_run(request, skill, key, run_id)``, when given, runs
    after it, before a POST starts a run, off the event loop; a response it returns refuses
    the run.

    ``detach=True`` lets a run finish and store its answer after its reader disconnects;
    without it the run is cancelled and stores nothing. It needs ``RUN_TIMEOUT_SECONDS`` and
    a conversation store that outlives the request, or is refused at construction. See
    [Detached answers](answers.md#detached-answers).

    ``instructions_for_request`` and ``deps_factory`` are as on an ``AGUIServer``, with two
    differences. The request ``deps_factory`` receives has the built ``RunAgentInput`` as its
    JSON body. On a shared skill both receive the tool-facing request, never the reader's.
    See [Host hooks](answers.md#host-hooks).

    A skill with ``shared_subject`` stores one answer per subject and version for every
    reader ``subject`` admits, owned by the mount (``id=`` is then required). Its run's
    tools see ``AnonymousUser``, or the account ``shared_user(request)`` returns, which
    must be active, not staff, not a superuser and without a usable password. They are
    only those whose ``annotations.readOnlyHint`` is true: ``read_only_tools`` does not
    apply. See [Shared answers](answers.md#shared-answers).

    ``run_store`` and ``conversation_store`` are required. A
    ``DjangoSessionConversationStore`` never keeps an answer, so a system check,
    ``django_ag_ui.W002``, warns of a mount on one. Requests must be authenticated.
    ``connectors=``, ``step_store=`` and ``firing_queue=`` are refused: a connector call
    waits on the user's approval, and this mount has no route to resume a run. See
    [Answers](answers.md).
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        skills: Sequence[AnswerSkill],
        run_store: RunStore | None,
        conversation_store: ConversationStore | None,
        read_only_tools: Iterable[str] = (),
        shared_user: Callable[[HttpRequest], Any] | None = None,
        model: Any = None,
        instructions: str | None = None,
        instructions_for_request: Callable[[HttpRequest], str] | None = None,
        deps_factory: Callable[[HttpRequest], AgentDeps] | None = None,
        before_run: BeforeRun | None = None,
        audit_logger: AuditLogger | None = None,
        csrf_exempt: bool | None = None,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        throttle: Throttle | None = None,
        toolsets: list[Any] | None = None,
        capabilities: list[Any] | None = None,
        mcp_server: Any = None,
        service_specs: Any = None,
        provider: Any = None,
        config: AGUIConfig | None = None,
        thread_events: bool = False,
        detach: bool = False,
        namespace: str = DEFAULT_NAMESPACE,
        id: str | None = None,
        name: str | None = None,
        description: str | None = None,
        **refused: Any,
    ) -> None:
        if refused:
            raise ImproperlyConfigured(f"AnswersServer does not take {', '.join(sorted(refused))}")
        if before_run is not None and is_async_hook(before_run):
            raise ImproperlyConfigured("AnswersServer before_run must be synchronous")
        if run_store is None or conversation_store is None:
            raise ImproperlyConfigured("AnswersServer needs run_store= and conversation_store=")
        names = [skill.name for skill in skills]
        if len(set(names)) != len(names):
            raise ImproperlyConfigured(f"AnswersServer skills repeat a name: {names}")
        if any(skill.shared for skill in skills):
            if id is None:
                raise ImproperlyConfigured("AnswersServer with a shared skill needs id=")
            sentinel(id)
            if isinstance(conversation_store, DjangoSessionConversationStore):
                raise ImproperlyConfigured(
                    "a shared skill needs a conversation store scoped by owner, not the session"
                )
        unkept = (DjangoSessionConversationStore, NullConversationStore)
        if detach and isinstance(conversation_store, unkept):
            raise ImproperlyConfigured(
                "AnswersServer(detach=True) needs a conversation store that keeps an answer "
                "after its request, not the session or none"
            )
        self._answer_skills = {skill.name: skill for skill in skills}
        self._answers_run_store = run_store
        self._host_conversations = conversation_store
        self._shared_user = shared_user
        self._answer_instructions_for_request = instructions_for_request
        self._before_run = before_run
        self._thread_events = thread_events
        self._detach = detach
        conversations = AnswerConversations(conversation_store)
        self._answer_conversations = conversations
        named = list(read_only_tools)
        allowed = ReadOnlyTools([*named, CLIENT_CONTEXT_TOOL])
        super().__init__(
            registry,
            model=model,
            instructions=instructions,
            audit_logger=audit_logger,
            csrf_exempt=csrf_exempt,
            get_user=get_user,
            authorize=authorize,
            conversation_store=conversations,
            deps_factory=deps_factory,
            throttle=throttle,
            toolsets=toolsets,
            capabilities=[allowed, *(capabilities or [])],
            mcp_server=mcp_server,
            service_specs=service_specs,
            provider=provider,
            config=config,
            namespace=namespace,
            run_store=run_store,
            id=id,
            name=name,
            description=description,
        )
        if detach and not self._config.run_timeout_seconds:
            raise ImproperlyConfigured("AnswersServer(detach=True) needs RUN_TIMEOUT_SECONDS")
        self._refuse_gated(registry, named)
        for skill in skills:
            if skill.shared:
                self._refuse_context_name([*(toolsets or []), *skill.toolsets])
        self._view.__class__ = _AnswersAGUIView

    def _refuse_context_name(self, toolsets: list[Any]) -> None:
        """A shared run keeps the context tool by name, so no host tool may take that name."""
        names = self._view._claimed_names() | set(self._view._service_specs or {})
        for toolset in toolsets:
            if isinstance(toolset, FunctionToolset):
                names.update(toolset.tools)
        if CLIENT_CONTEXT_TOOL in names:
            raise ImproperlyConfigured(
                f"a shared skill refuses a host tool named {CLIENT_CONTEXT_TOOL!r}"
            )

    def _refuse_gated(self, registry: ToolRegistry, named: list[str]) -> None:
        """Refuse a named tool the guard gates by name or registry flag, all it knows here."""
        if not self._config.tool_guard.enabled:
            return
        guard = ToolGuard(registry, config=self._config.tool_guard)
        for name in named:
            if guard.requires_approval(ToolDefinition(name=name)):
                raise ImproperlyConfigured(
                    f"AnswersServer read_only_tools names {name!r}, which TOOL_GUARD gates: "
                    "an answer run has no one to approve it"
                )

    def _build_patterns(self) -> list[URLPattern]:
        # Authorized by AnswersView: get_user= here would resolve the reader in place of the owner.
        follow = _AnswerEventsView(
            self._answers_run_store,
            self._answer_conversations,
            config=self._config,
            live_runs=self._view.live_runs,
            csrf_exempt=self._policy["csrf_exempt"],
        )
        answers = AnswersView(
            self._answer_skills,
            self._view,
            self._answers_run_store,
            self._answer_conversations,
            follow=follow,
            mount_id=self.id,
            shared_user=self._shared_user,
            instructions=self._view._resolve_instructions(),
            instructions_for_request=self._answer_instructions_for_request,
            before_run=self._before_run,
            detach=self._detach,
            get_user=self._policy["get_user"],
            authorize=self._policy["authorize"],
            csrf_exempt=self._policy["csrf_exempt"],
        )
        answer = path("answers/<str:skill>/", answers, name="answer")
        patterns: list[URLPattern] = [
            CheckedPattern(answer, self._session_store_warnings),
            path("answers/<str:skill>/events/", answers, {"follow": True}, name="answer_events"),
        ]
        if self._detach:
            patterns.append(
                path("answers/<str:skill>/cancel/", answers, {"cancel": True}, name="answer_cancel")
            )
        if self._thread_events:
            events = self._events_view(self._answers_run_store)
            patterns.append(path("threads/<str:thread_id>/events/", events, name="thread_events"))
        return patterns

    def _session_store_warnings(self) -> list[CheckMessage]:
        if not _in_session(self._host_conversations):
            return []
        return [
            CheckWarning(
                f"AnswersServer {self.namespace!r}: DjangoSessionConversationStore never keeps an "
                "answer, because Django saves the session before the run ends, so every POST "
                "pays for a new run.",
                hint="Use a store that writes to a model, such as DefaultConversationStore of "
                f"django_spec_agents.contrib.store, or silence {SESSION_STORE_CHECK_ID} when a "
                "subclass saves the session itself.",
                id=SESSION_STORE_CHECK_ID,
            )
        ]

    def _events_view(self, run_store: RunStore) -> EventsView:
        view = super()._events_view(run_store)
        view.__class__ = _AnswerEventsView
        return view


class _AnswersAGUIView(DjangoAGUIView):
    """A shared run's deps, MCP bridge and tool filter come from its tool-facing request."""

    def _build_deps(self, request: HttpRequest) -> AgentDeps:
        """Either kind's deps, the resolved subject added to a ``call_context`` dict."""
        tool, run = tool_request_for(request), AnswerRun.of(request)
        assert run is not None
        if self._deps_factory is None:
            deps = super()._build_deps(request) if tool is None else shared_deps(tool)
        else:
            built = copy.copy(request if tool is None else tool)
            built._body = run.body
            setattr(request, _DEPS_REQUEST, built)
            deps = self._deps_factory(built)
        context = getattr(deps, "call_context", None)
        if isinstance(context, dict):
            context[ANSWER_SUBJECT] = run.subject
        return deps

    async def _stored_conversation(
        self, request: HttpRequest, thread_id: str
    ) -> Conversation | None:
        """An answer run starts from nothing: the kept row is the previous answer, not context."""
        return None

    def _persists_partial(self, request: HttpRequest) -> bool:
        """Only a completed answer run writes the row; a failed one keeps the previous answer."""
        return False

    def _run_toolsets(self, request: HttpRequest) -> list[Any]:
        run = AnswerRun.of(request)
        assert run is not None and run.skill is not None
        return [*super()._run_toolsets(request), *run.skill.toolsets]

    def _run_instructions(self, request: HttpRequest) -> str:
        run = AnswerRun.of(request)
        assert run is not None
        return run.instructions

    def _mcp_toolsets(self, request: HttpRequest, seen: set[str]) -> list[Any]:
        tool = tool_request_for(request)
        return super()._mcp_toolsets(request if tool is None else tool, seen)

    def _run_capabilities(
        self, request: HttpRequest, run_input: Any, resume_from: str | None
    ) -> list[Any]:
        capabilities = super()._run_capabilities(request, run_input, resume_from)
        shared, run = SharedAnswerRun.of(request), AnswerRun.of(request)
        assert run is not None and run.skill is not None
        if run.skill.tools is not None:
            capabilities = [*capabilities, _SkillTools(run.skill.tools)]
        if shared is not None:
            return [*capabilities, SharedAnswerTools(shared, self._resolve_audit_logger())]
        return [*capabilities, FailedToolCalls(run)]


class _AnswerEventsView(EventsView):
    """Replays only the stored answer its followed run wrote, never a kept earlier one."""

    def _serves(self, thread_id: str) -> bool:
        return True

    async def _stored(
        self, request: HttpRequest, thread_id: str, run_id: str
    ) -> Conversation | None:
        assert isinstance(self._conversations, AnswerConversations)
        if not await self._conversations.wrote(thread_id, run_id, request=request):
            return Conversation(thread_id)
        return await super()._stored(request, thread_id, run_id)


def _in_session(store: object) -> bool:
    """Whether ``store`` writes to the session, also under the scope the docs put over it."""
    while isinstance(store, ScopedConversationStore):
        store = getattr(store, "_inner", None)
    return isinstance(store, DjangoSessionConversationStore)


@dataclass
class _SkillTools(AbstractCapability[Any]):
    """A skill's ``tools=``: keeps only those names, and the context tool that carries the subject.

    Only a filter: the mount's ``ReadOnlyTools`` still applies, so it can narrow and never widen."""

    tools: Iterable[str]

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        kept = {*self.tools, CLIENT_CONTEXT_TOOL}
        return [tool for tool in tool_defs if tool.name in kept]


__all__ = ["AnswersServer"]
