from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from asgiref.sync import async_to_sync
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db.models import prefetch_related_objects
from django.http import Http404, HttpRequest, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_service_specs import NotPermitted
from django_spec_agents import ToolGuard
from django_spec_agents.named_agents import (
    AbstractNamedAgent,
    create_named_agent,
    disable_named_agent,
    enable_named_agent,
    set_agent_limits,
    update_named_agent,
)
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.utils import (
    AuthorizePredicate,
    GetUser,
    auth_error_response,
    authorize,
    is_unawaited,
)
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.mentions.resolve_from_source import resolve_from_source
from django_ag_ui.mentions.types.agent_mention_source import AgentMentionSource
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource
from django_ag_ui.named_agents.named_agent_row import named_agent_row
from django_ag_ui.named_agents.utils import (
    MAX_TEXT_LENGTHS,
    admits,
    read_body,
    read_draft,
    read_limits,
    read_switch,
    refusal,
)
from django_ag_ui.routines.utils import grantable_entries

_WRITES = frozenset({"POST", "PUT", "PATCH"})
_REFUSED = "You may not do this."


class NamedAgentEditorView:
    """The named agents of one mount: those who see one read it, and its editors change it.

    Mounted by [`AGUIServer`][django_ag_ui.AGUIServer] with ``named_agents=`` at
    ``named-agents/``, and with ``named_agent_editor=True`` also at ``named-agents/<id>/``. It
    holds the agents that the model's ``agent_policy()`` shows the caller in ``visible`` and
    whose ``agent_id`` is the mount's ``id``. Every write goes through django-spec-agents' own
    functions, which ask the policy again on the locked row:

    - ``GET   named-agents/``      → ``{"agents": [...], "canCreate"}``, and ``grantable``
      when the caller may set the limits of one;
    - ``POST  named-agents/``      → create from ``name``, ``description`` and
      ``instructions`` (``201``);
    - ``PUT   named-agents/<id>/`` → replace those three;
    - ``PATCH named-agents/<id>/`` → ``{"enabled"}`` turns it on or off, and ``{"limits"}``
      replaces what it may spend and the tools it may use on its own. Exactly one of the two.

    Without ``editable`` only the ``GET`` is served, and no row may be changed.

    An agent the caller does not see is a ``404``, and one they see and may not write a ``403``.
    A broken rule is a ``400`` with its ``field``. Turning on an agent whose sponsor may not
    answer for it is a ``409`` with the code ``needs_sponsor``, unless ``answerForIt`` makes the
    caller its sponsor.

    The policy's optional methods are ``new_agent``, ``can_set_limits``, ``sponsor_name`` and
    ``row_extras``: see [Named agents](named-agents.md). CSRF and authentication are the skill
    editor's: an unstated ``csrf_exempt`` is ``False``, and a write must be
    ``application/json`` (else ``415``).
    """

    def __init__(
        self,
        model: type[AbstractNamedAgent],
        *,
        agent_id: str,
        guard: ToolGuard,
        tool_defs: Callable[[HttpRequest], list[ToolDefinition]],
        editable: bool = True,
        mentions: Sequence[MentionSource] = (),
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        if model.agent_policy() is None:
            raise ImproperlyConfigured(f"{model.__name__}.agent_policy() must return its policy")
        stored = {field.name for field in model._meta.concrete_fields}
        if missing := [text for text in MAX_TEXT_LENGTHS if text not in stored]:
            raise ImproperlyConfigured(
                f"{model.__name__} has no field for {', '.join(missing)}: named-agents/ lists and "
                "edits all three texts of an agent"
            )
        self._model = model
        self._agent_id = agent_id
        self._guard = guard
        self._tool_defs = tool_defs
        self._editable = editable
        self._sources = [
            source
            for source in mentions
            if isinstance(source, AgentMentionSource) and AGENT_PRINCIPAL_KIND in source.kinds
        ]
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = csrf_exempt is True

    def __call__(self, request: HttpRequest, named_agent_id: str | None = None) -> HttpResponseBase:
        deny = authorize(
            request,
            get_user=self._get_user,
            require_authenticated=self._require_authenticated,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        allowed = self._methods(named_agent_id)
        if request.method not in allowed:
            return HttpResponseNotAllowed(allowed)
        if request.method in _WRITES and request.content_type != "application/json":
            return JsonResponse({"error": "a write must be application/json"}, status=415)
        try:
            if request.method == "GET":
                return self._list(request)
            if named_agent_id is None:
                written = self._create(request)
            else:
                written = self._change(request, named_agent_id)
        except ValidationError as error:
            return refusal(error)
        except (PermissionDenied, NotPermitted) as error:
            return JsonResponse({"error": str(error) or _REFUSED}, status=403)
        if written is None:
            return JsonResponse({"error": "not found"}, status=404)
        status = 201 if request.method == "POST" else 200
        return JsonResponse(self._written_row(request, written), status=status)

    def _methods(self, named_agent_id: str | None) -> list[str]:
        if named_agent_id is not None:
            return ["PUT", "PATCH"] if self._editable else []
        return ["GET", "POST"] if self._editable else ["GET"]

    def _list(self, request: HttpRequest) -> HttpResponseBase:
        rows = self._rows(request, self._visible(request))
        body = {"agents": rows, "canCreate": self._editable and self._offers_create(request)}
        if any(row["canSetLimits"] for row in rows):
            body["grantable"] = grantable_entries(self._guard, self._tool_defs(request))
        return JsonResponse(body)

    def _create(self, request: HttpRequest) -> Any:
        if not self._may_create(request):
            raise PermissionDenied("You may not create a named agent.")
        draft = read_draft(read_body(request))
        return create_named_agent(self._model, request, draft, agent_id=self._agent_id)

    def _change(self, request: HttpRequest, named_agent_id: str) -> Any:
        """The agent as written, or ``None`` where the caller sees no such agent."""
        seen = self._visible(request)
        agent = next((each for each in seen if str(each.pk) == named_agent_id), None)
        if agent is None:
            return None
        if not admits(self._policy(), "can_write", request, agent):
            raise PermissionDenied("You may not change this agent.")
        try:
            return self._write(request, agent)
        except self._model.DoesNotExist:
            return None

    def _write(self, request: HttpRequest, agent: Any) -> Any:
        body = read_body(request)
        if request.method == "PUT":
            return update_named_agent(request, agent, read_draft(body))
        if ("enabled" in body) == ("limits" in body):
            raise ValidationError("Send exactly one of 'enabled' and 'limits'.")
        if "limits" in body:
            return self._limit(request, agent, body["limits"])
        enabled, answers = read_switch(body)
        if not enabled:
            return disable_named_agent(request, agent)
        # An anonymous caller's offer counts for nothing, which leaves the contract's 409.
        user = getattr(request, "user", None)
        answers = answers and getattr(user, "is_authenticated", False)
        return enable_named_agent(request, agent, answer_for_it=answers)

    def _limit(self, request: HttpRequest, agent: Any, asked: Any) -> Any:
        if not admits(self._policy(), "can_set_limits", request, agent):
            raise PermissionDenied("You may not set the limits of this agent.")
        limits = read_limits(self._model, asked)
        if added := set(limits.tools) - set(agent.charter_tools):
            unknown = sorted(added - {tool_def.name for tool_def in self._tool_defs(request)})
            if unknown:
                said = f"This agent cannot be given {', '.join(unknown)}."
                raise ValidationError({"ownTools": said})
        return set_agent_limits(request, agent, limits)

    def _visible(self, request: HttpRequest) -> list[Any]:
        """The mount's own agents the caller sees, once each, however ``visible`` joins."""
        visible: Any = self._policy().visible(request)
        return list(dict.fromkeys(each for each in visible if each.agent_id == self._agent_id))

    def _policy(self) -> Any:
        return self._model.agent_policy()

    def _offers_create(self, request: HttpRequest) -> bool:
        """A policy that refuses by raising offers no create, and the list is still read."""
        try:
            return self._may_create(request)
        except (PermissionDenied, NotPermitted, ValidationError):
            return False

    def _may_create(self, request: HttpRequest) -> bool:
        """Whether the policy starts a new agent for this caller, and would let them save it."""
        policy = self._policy()
        make = getattr(policy, "new_agent", None)
        if not callable(make):
            return False
        agent = make(request)
        if agent is None or is_unawaited(policy, "new_agent", agent):
            return False
        agent.agent_id = self._agent_id
        return admits(policy, "can_write", request, agent)

    def _written_row(self, request: HttpRequest, agent: Any) -> dict[str, Any]:
        """Django answers either error below with a refusal, and this write was not refused."""
        try:
            return self._rows(request, [agent])[0]
        except (PermissionDenied, Http404) as error:
            raise RuntimeError(
                "The agent was saved, and its policy then refused its row"
            ) from error

    def _rows(self, request: HttpRequest, agents: list[Any]) -> list[dict[str, Any]]:
        policy, reached = self._policy(), self._reached(request, agents)
        prefetch_related_objects(agents, "sponsor")
        return [
            named_agent_row(
                policy,
                request,
                agent,
                can_mention=agent.handle in reached,
                editable=self._editable,
            )
            for agent in agents
        ]

    def _reached(self, request: HttpRequest, agents: list[Any]) -> set[str]:
        """Whom a mention reaches: the policy says yes, and for one that is on so does the run."""
        if not self._sources:
            return set()
        policy = self._policy()
        named = [agent for agent in agents if admits(policy, "can_mention", request, agent)]
        refs = [
            MentionRef(id=agent.handle, kind=AGENT_PRINCIPAL_KIND, label="", text="")
            for agent in named
        ]
        reached = {agent.handle for agent in named if not agent.enabled}
        for source in self._sources:
            found = async_to_sync(resolve_from_source)(source, refs, request)
            reached |= {ref.id for ref in found}
        return reached


__all__ = ["NamedAgentEditorView"]
