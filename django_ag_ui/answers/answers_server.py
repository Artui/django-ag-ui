from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.urls import URLPattern, path
from django_spec_agents import ToolGuard
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.utils import AuthorizePredicate, GetUser
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.build_client_context_toolset import TOOL_NAME as CLIENT_CONTEXT_TOOL
from django_ag_ui.agent.types.throttle import Throttle
from django_ag_ui.answers.answers_view import AnswersView
from django_ag_ui.answers.read_only_tools import ReadOnlyTools
from django_ag_ui.answers.types.answer_skill import AnswerSkill
from django_ag_ui.config.types.ag_ui_config import AGUIConfig

DEFAULT_NAMESPACE = "answers"


class AnswersServer(AGUIServer):
    """A mount that serves one-click answers about a subject, and no free-form endpoint.

    Mount it with ``path("answers/", answers.urls)``. It serves only two routes:

    - ``answers/<skill>/``: ``GET ?subject=<id>`` answers ``200 {thread_id, status, text,
      generated_at}`` for the current answer, ``status`` being ``"done"`` or
      ``"running"``, or 404. ``POST {subject, regenerate?}`` answers the stored answer
      when it is current, else streams a new run's AG-UI events. A POST while the
      answer runs answers 409 with its ``thread_id``, for ``events/`` to follow.
    - ``threads/<id>/events/``: follows a running answer, as on an
      [`AGUIServer`][django_ag_ui.AGUIServer].

    There is no ``""`` POST, ``resume/`` or ``fork/``: the client never sends a
    ``RunAgentInput``. The server builds each run from the skill's prompt, with no
    client tools, and the run sees only read-only tools: those whose
    ``annotations.readOnlyHint`` is true, and the names in ``read_only_tools``. With
    ``TOOL_GUARD`` on, naming a tool the guard gates by name or registry flag is refused
    here; a call the guard gates otherwise fails, since no one can approve it.

    The thread id of an answer is derived on the server from the caller, the skill, its
    prompt's revision, the subject id and the subject's version, so each user has their
    own answers and a changed version or prompt is a new answer. ``regenerate`` deletes
    the stored answer before running it again. ``throttle`` applies to every POST, since
    each one may be a paid run.

    ``run_store`` and ``conversation_store`` are required. Requests must be
    authenticated. ``connectors=``, ``step_store=`` and ``firing_queue=`` are refused:
    a connector call waits on the user's approval, and this mount has no route to
    resume a run. See [Answers](answers.md).
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        skills: Sequence[AnswerSkill],
        run_store: RunStore | None,
        conversation_store: ConversationStore | None,
        read_only_tools: Iterable[str] = (),
        model: Any = None,
        instructions: str | None = None,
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
        namespace: str = DEFAULT_NAMESPACE,
        id: str | None = None,
        name: str | None = None,
        description: str | None = None,
        **refused: Any,
    ) -> None:
        if refused:
            raise ImproperlyConfigured(f"AnswersServer does not take {', '.join(sorted(refused))}")
        if run_store is None or conversation_store is None:
            raise ImproperlyConfigured("AnswersServer needs run_store= and conversation_store=")
        names = [skill.name for skill in skills]
        if len(set(names)) != len(names):
            raise ImproperlyConfigured(f"AnswersServer skills repeat a name: {names}")
        self._answer_skills = {skill.name: skill for skill in skills}
        self._answers_run_store = run_store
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
            conversation_store=conversation_store,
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
        self._refuse_gated(registry, named)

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
        answers = AnswersView(
            self._answer_skills,
            self._view,
            self._answers_run_store,
            self._conversation_store,
            get_user=self._policy["get_user"],
            authorize=self._policy["authorize"],
            csrf_exempt=self._policy["csrf_exempt"],
        )
        events = self._events_view(self._answers_run_store)
        return [
            path("answers/<str:skill>/", answers, name="answer"),
            path("threads/<str:thread_id>/events/", events, name="thread_events"),
        ]


__all__ = ["AnswersServer"]
