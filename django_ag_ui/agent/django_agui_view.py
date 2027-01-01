from __future__ import annotations

import asyncio
import json
import logging
import warnings
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any, cast

from ag_ui.core import AssistantMessage, Message, RunAgentInput, ToolMessage, UserMessage
from asgiref.sync import markcoroutinefunction, sync_to_async
from django.core.exceptions import ImproperlyConfigured
from django.core.handlers.asgi import ASGIRequest
from django.db import router
from django.db.models import Q
from django.http import (
    HttpRequest,
    HttpResponseNotAllowed,
    JsonResponse,
    StreamingHttpResponse,
)
from django.http.response import HttpResponseBase
from django_spec_agents import (
    IdentifierTooLongError,
    RunNotParkedError,
    ToolGuard,
    preflight_identifiers,
)
from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.attachment_toolset import build_attachment_toolset
from django_spec_agents.agent.build_model import build_model
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.agent.types.agent_factory_fn import AgentFactoryFn
from django_spec_agents.child_sessions.act_as_stored_chain import act_as_stored_chain
from django_spec_agents.child_sessions.child_lineage_for import child_lineage_for
from django_spec_agents.child_sessions.types.child_session_spend import ChildSessionSpend
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.null_attachment_store import NullAttachmentStore
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.run_id_reused_error import RunIdReusedError
from django_spec_agents.persistence.types.attachment_store import AttachmentStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from django_spec_agents.persistence.utils import owner_id_for
from django_spec_agents.policy.audit.null_audit_logger import NullAuditLogger
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.utils import AuthorizePredicate, aauthorize, auth_error_response
from pydantic import ValidationError
from pydantic_ai import Agent, DeferredToolResults
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.toolsets.function import FunctionToolset
from pydantic_ai.ui._adapter import pending_tool_calls
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.agent.answers_its_page_calls import answers_its_page_calls
from django_ag_ui.agent.approved_calls import approved_calls
from django_ag_ui.agent.as_last_held import as_last_held
from django_ag_ui.agent.asked_again import asked_again
from django_ag_ui.agent.build_a2ui_toolset import build_a2ui_toolset
from django_ag_ui.agent.build_mcp_bridge import build_mcp_bridge
from django_ag_ui.agent.claimed_approvals import ClaimedApprovals
from django_ag_ui.agent.compacted_away_turn import compacted_away_turn
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.dump_a2ui_catalog import dump_a2ui_catalog
from django_ag_ui.agent.edited_arguments import edited_arguments
from django_ag_ui.agent.headless_throttled_error import HeadlessThrottledError
from django_ag_ui.agent.held_approvals import held_approvals
from django_ag_ui.agent.held_history import held_history
from django_ag_ui.agent.keep_edited_arguments import KeepEditedArguments
from django_ag_ui.agent.keeps_runs import keeps_runs
from django_ag_ui.agent.kept_guides import kept_guides
from django_ag_ui.agent.lend_answered_by import lend_answered_by
from django_ag_ui.agent.lend_named_by_server import lend_named_by_server
from django_ag_ui.agent.lend_sent_by_tool import lend_sent_by_tool
from django_ag_ui.agent.live_runs import LiveRuns
from django_ag_ui.agent.logged_start import logged_start
from django_ag_ui.agent.logged_steps import logged_steps
from django_ag_ui.agent.open_calls import open_calls
from django_ag_ui.agent.park_run import ParkRun
from django_ag_ui.agent.parked_approvals import parked_approvals
from django_ag_ui.agent.place_route_id import place_route_id
from django_ag_ui.agent.queued_browser_start import QueuedBrowserStart
from django_ag_ui.agent.ran_since import ran_since
from django_ag_ui.agent.read_row import read_row
from django_ag_ui.agent.replied_since import replied_since
from django_ag_ui.agent.run_owner import RunOwner
from django_ag_ui.agent.run_thread import RunThread
from django_ag_ui.agent.shown_from import shown_from
from django_ag_ui.agent.stamp_outcome import OUTCOME_FIELD
from django_ag_ui.agent.start_in_log import start_in_log
from django_ag_ui.agent.steps_of import steps_of
from django_ag_ui.agent.system_prompt import DEFAULT_SYSTEM_PROMPT
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.thread_busy_error import ThreadBusyError
from django_ag_ui.agent.thread_prompts_of import thread_prompts_of
from django_ag_ui.agent.types.before_chat_run import BeforeChatRun
from django_ag_ui.agent.types.stored_browser_input import StoredBrowserInput
from django_ag_ui.agent.types.throttle import Throttle
from django_ag_ui.agent.types.widget_tools import WidgetTools
from django_ag_ui.agent.uncalled_results import uncalled_results
from django_ag_ui.agent.unheld_approvals import unheld_approvals
from django_ag_ui.agent.unshown_ids import unshown_ids
from django_ag_ui.agent.utils import (
    IDENTIFIER_TOO_LONG_CODE,
    WAITING_MARK,
    a2ui_validator,
    answered_calls,
    claim_headless,
    give_back,
    is_async_hook,
    is_permission_refusal,
    is_queued_input,
    left_open,
    parked_run,
    posted_a2ui_catalog,
    settled_run,
    without_answered_by,
)
from django_ag_ui.agent.waiting_approvals import waiting_approvals
from django_ag_ui.agent.with_a2ui_action import with_a2ui_action
from django_ag_ui.agent.with_a2ui_catalog import with_a2ui_catalog
from django_ag_ui.agent.with_held_arguments import with_held_arguments
from django_ag_ui.agent.with_prompts_ahead import with_prompts_ahead
from django_ag_ui.agent.with_server_files import with_server_files
from django_ag_ui.agent.with_stopped_results import with_stopped_results
from django_ag_ui.agent.without_cleaned_files import without_cleaned_files
from django_ag_ui.agent.without_lone_answers import without_lone_answers
from django_ag_ui.agent.without_subagent_messages import without_subagent_messages
from django_ag_ui.agent.work_item_thread_error import WorkItemThreadError
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.ag_ui_config import AGUIConfig
from django_ag_ui.constants import A2UI_RENDER_TOOL_NAME, DETACH_PROP, RUN_LEASE
from django_ag_ui.mentions.types.mention_source import MentionSource
from django_ag_ui.persistence.split_guides_offered import split_guides_offered
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.stopped_results import stopped_results
from django_ag_ui.persistence.stored_for_caller import stored_for_caller
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.reject_async_throttle import reject_async_throttle
from django_ag_ui.resolve_csrf_exempt import resolve_csrf_exempt
from django_ag_ui.warn_if_csrf_unstated import warn_if_csrf_unstated

_logger = logging.getLogger("django_ag_ui.agent")
_CALL_EVENTS = frozenset({"TOOL_CALL_START", "TOOL_CALL_RESULT"})
_NOT_RUN = frozenset({"denied", "interrupted"})


class DjangoAGUIView:
    """An async Django view that serves an AG-UI endpoint.

    Bridges a Django ``HttpRequest`` to Pydantic-AI's ``AGUIAdapter`` without
    Starlette: it parses the posted ``RunAgentInput``, builds a Pydantic-AI
    ``Agent`` from the server-side tool registry, and returns a
    ``StreamingHttpResponse`` of AG-UI events (Server-Sent Events). Frontend
    tools declared in the request are merged by the adapter automatically.

    The view is a callable instance, so configuration lives on ``self`` and a
    project can mount several with independent registries. ``model``,
    ``instructions``, and ``audit_logger`` fall back to the ``DJANGO_AG_UI``
    settings when not passed explicitly.

    The agent is built once and reused by every run; ``model_for_request`` and
    ``instructions_for_request`` are the only per-request hooks on it, and
    everything else varies by riding the *run* instead. ``agent_factory`` takes
    over construction wholesale — see [`AGUIServer`][django_ag_ui.AGUIServer] for what
    that turns off.

    ``widget_toolset`` takes the request, the run's input, the history a resume loaded
    (``None`` for a run that posts its own) and whether a person started the run. It
    returns the ``FunctionToolset`` that reads the saved widget the run is about
    (``read_widget``) and, for a person's run, replaces it (``update_widget``), or
    ``None`` for a run about none. ``AGUIServer`` sets it when it serves widgets; leave
    it unset otherwise.

    ``routine_toolset`` takes a run's request and returns the toolset that writes its
    caller's routines. Only a run a person started is offered it: never one started
    through ``start_headless``, nor a turn in a child session's thread. ``AGUIServer``
    sets it with ``routine_authoring=True``.

    ``mentions`` are the [`MentionSource`][django_ag_ui.MentionSource]s a run resolves what
    its user messages mention with. ``AGUIServer`` checks them and serves their route.

    ``work_items`` is your django-spec-agents ``AbstractWorkItem`` subclass, for a mount that
    runs named agents. A thread with a stored chain runs as that chain, every link looked up
    again, and a thread of a work item with no stored lineage is refused. ``acting_routines`` is
    the ``AbstractRoutine`` subclass whose rows may have an ``actor``: its named agents look the
    links up on a mount without ``work_items``. Once it is deleted, the thread of such a routine's
    last firing is refused, and so is an answer to a parked run of any deleted thread.
    ``AGUIServer`` sets it from ``routine_model=``.

    **Authentication is the host's responsibility, and the view fails closed.**
    Tools (and the MCP bridge) act as ``request.user``; if your
    middleware hasn't authenticated the request, that is ``AnonymousUser`` — a
    data-exposure footgun. ``require_authenticated`` therefore defaults to
    **True**: an anonymous request gets a 401 before any agent runs. Pass
    ``require_authenticated=False`` to serve anonymous runs deliberately, and/or
    a ``get_user(request)`` hook to establish the user (e.g. from a token)
    before tools run. ``get_user`` may be **sync or async**; a sync hook runs
    off the event loop, so a plain ORM token lookup is fully supported. A hook
    that raises propagates as an unhandled error (500) — return
    ``AnonymousUser`` (or ``None``) for a clean 401 instead.

    **CSRF:** the view is CSRF-exempt unless told otherwise, because AG-UI
    clients typically authenticate via headers (Bearer / API key), where CSRF
    does not apply. If your deployment authenticates with **session cookies**,
    pass ``csrf_exempt=False`` and send the CSRF token from the client — tools
    act as ``request.user``, so a cookie-auth endpoint without CSRF protection
    lets any third-party page drive the agent as the logged-in user (mitigated,
    not eliminated, by Django's default ``SameSite=Lax`` cookie). Leaving
    ``csrf_exempt`` unset while supplying no ``get_user`` warns at
    construction: that pairing states nothing about how requests authenticate,
    and the likeliest reading is the dangerous one. Any of the three answers
    silences it.
    """

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        model: Any = None,
        instructions: str | None = None,
        model_for_request: Callable[[HttpRequest], Any] | None = None,
        instructions_for_request: Callable[[HttpRequest], str] | None = None,
        audit_logger: AuditLogger | None = None,
        csrf_exempt: bool | None = None,
        require_authenticated: bool = True,
        get_user: Callable[[HttpRequest], Any]
        | Callable[[HttpRequest], Awaitable[Any]]
        | None = None,
        authorize: AuthorizePredicate | None = None,
        toolsets: list[Any] | None = None,
        capabilities: list[Any] | None = None,
        agent_factory: AgentFactoryFn | None = None,
        mcp_server: Any = None,
        service_specs: dict[str, Any] | None = None,
        spec_source: Any = None,
        spec_capability: Any = None,
        spec_docstring_descriptions: bool = False,
        provider: Any = None,
        attachment_store: AttachmentStore | None = None,
        conversation_store: ConversationStore | None = None,
        step_store: Callable[[HttpRequest], Any] | None = None,
        deps_factory: Callable[[HttpRequest], AgentDeps] | None = None,
        throttle: Throttle | None = None,
        headless_throttle: Throttle | None = None,
        before_run: BeforeChatRun | None = None,
        config: AGUIConfig | None = None,
        run_store: RunStore | None = None,
        agent_id: str | None = None,
        inbound_queue: InboundQueue | None = None,
        child_spend: ChildSessionSpend | None = None,
        queued: QueuedBrowserStart | None = None,
        waker: Callable[
            [HttpRequest, str], Awaitable[Callable[[RunOutcome], Awaitable[None]] | None]
        ]
        | None = None,
        connectors: Any = None,
        guides: Sequence[Any] = (),
        guide_budget: int | None = None,
        guide_visible: Callable[[HttpRequest, Any], bool] | None = None,
        widget_toolset: Callable[[HttpRequest, Any, Any, bool], Any] | None = None,
        routine_toolset: Callable[[HttpRequest], Any] | None = None,
        mentions: Sequence[MentionSource] = (),
        work_items: Any = None,
        acting_routines: Any = None,
    ) -> None:
        self._registry = registry
        self._model = model
        self._instructions = instructions
        # Enumerable per-request hooks: a hook handed the whole request could read it all.
        self._model_for_request = model_for_request
        self._instructions_for_request = instructions_for_request
        self._audit_logger = audit_logger
        self._toolsets = toolsets
        self._capabilities = capabilities
        self._agent_factory = agent_factory
        self._mcp_server = mcp_server
        self._service_specs = service_specs
        self._spec_source = spec_source
        self._spec_capability = spec_capability
        self._spec_docstring_descriptions = spec_docstring_descriptions
        self._provider = provider
        self._attachment_store = attachment_store
        self._conversation_store: ConversationStore = (
            conversation_store if conversation_store is not None else NullConversationStore()
        )
        self._step_store = step_store
        self._run_store = run_store
        self._agent_id = agent_id
        self._inbound_queue = inbound_queue
        self._child_spend = child_spend
        self._queued = queued
        self._waker = waker
        self._connectors = connectors
        self._guides = tuple(guides)
        self._guide_budget = guide_budget
        self._guide_visible = guide_visible
        self._widget_toolset = widget_toolset
        self._routine_toolset = routine_toolset
        self._mentions = tuple(mentions)
        self._work_items = work_items
        self._acting_routines = acting_routines
        self._owners: set[asyncio.Task[Any]] = set()
        self._deps_factory = deps_factory
        reject_async_throttle(throttle, allows="run")
        self._throttle = throttle
        reject_async_throttle(headless_throttle, allows="run")
        self._headless_throttle = headless_throttle
        if before_run is not None and is_async_hook(before_run):
            raise ImproperlyConfigured("before_run must be synchronous")
        self._before_run = before_run
        self._config: AGUIConfig = config if config is not None else build_ag_ui_config()
        self._live_runs = LiveRuns() if self._config.live_reattach else None
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self._built_agent: Agent[AgentDeps, Any] | None = None
        self._require_a_model()
        if self._config.a2ui_enabled:
            a2ui_validator()
        self._check_a2ui_catalog()
        warn_if_csrf_unstated(csrf_exempt, get_user)
        self.csrf_exempt = resolve_csrf_exempt(csrf_exempt)
        markcoroutinefunction(cast("Any", self))

    async def __call__(
        self, request: HttpRequest, *, resume_from: str | None = None
    ) -> HttpResponseBase:
        """Serve a run, optionally resuming / forking from a prior run's snapshot."""
        self._warn_if_not_asgi(request)
        deny = await self._authorize(request)
        if deny is not None:
            return auth_error_response(deny)
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        throttled = await self.throttled(request)
        if throttled is not None:
            return throttled
        try:
            run_input = _parsed_run_input(request.body)
        except ValidationError as error:
            return JsonResponse(
                {"error": "invalid RunAgentInput", "error_count": error.error_count()},
                status=400,
            )
        return await self._serve(request, run_input, resume_from)

    async def serve(self, request: HttpRequest, run_input: Any) -> HttpResponseBase:
        """Serve a run from a server-built ``run_input``; the caller authorized and throttled."""
        return await self._serve(request, _with_lists(run_input), None)

    async def _serve(
        self, request: HttpRequest, run_input: Any, resume_from: str | None
    ) -> HttpResponseBase:
        refused = _unprefixed(run_input) or self._invalid_answers(run_input)
        if refused is not None:
            return refused
        try:
            run_input = await self._with_stopped_results(request, run_input, resume_from)
            parked = await self._resume_parked(request, resume_from, run_input)
            ready = await self._ready(request, run_input, resume_from, parked=parked)
        except IdentifierTooLongError as error:
            return JsonResponse({"error": str(error), "code": IDENTIFIER_TOO_LONG_CODE}, status=400)
        if isinstance(ready, HttpResponseBase):
            return ready
        uncalled = uncalled_results(ready.run_input, resumes=resume_from is not None)
        if uncalled:
            body = {"error": "no message before those tool results makes their calls"}
            body = {**body, "calls": uncalled}
            return JsonResponse({**body, "thread_id": run_input.thread_id}, status=400)
        cut = _answers_what_it_cuts(ready)
        if cut:
            body = {"error": "a prompt sent again takes back the call it asked for", "calls": cut}
            return JsonResponse({**body, "thread_id": run_input.thread_id}, status=400)
        unanswered = await self._left_open(request, run_input, parked=parked)
        if unanswered is not None:
            return unanswered
        answers_run, asked = None, None
        if parked or resume_from is None:
            history = ready.options["message_history"]
            checked = await self._approved_run(request, ready.run_input, history)
            if isinstance(checked, HttpResponseBase):
                return checked
            approved_run, answered, asked = checked
            answers_run = resume_from or approved_run
            ready = replace(ready, run_input=answered)
        elif await self._answers_a_park(request, run_input):
            return JsonResponse({"error": "no resumable run", "run_id": resume_from}, status=404)
        elif run_input.resume:
            assert resume_from is not None
            resumed = await self._resumed_calls_of(resume_from, request, run_input)
            if isinstance(resumed, HttpResponseBase):
                return resumed
            asked = resumed
        ready = replace(ready, run_input=_naming(ready.run_input, answers_run))
        resumes = None if asked is not None and not asked.parked else answers_run
        refuses = ready.refusal is not None
        detached = not refuses and self._detaches(request, ready.run_input)
        if detached and self._queued is not None:
            body = {**json.loads(request.body), **_answering(ready.run_input, answers_run)}
            # Kept for the worker: by then the claim has made the thread running, not waiting.
            answers = parked or (
                resume_from is None and await self._answers_a_lost_thread(request, run_input, False)
            )
            stored = StoredBrowserInput(
                body=body,
                resume_from=resume_from,
                resume_parked=answers,
                asked_by=None if asked is None else asked.by,
                asked_calls=() if asked is None else tuple(sorted(asked.calls)),
                thread_stored=ready.options["thread_stored"],
            )
            declined = await self._declined(request, run_input)
            if declined is not None:
                return declined
            return await self._enqueue(request, run_input, stored, resumes)
        hidden = await self._hidden_guides(request)
        claims = self._claims(request, run_input.run_id, asked)
        options: dict[str, Any] = ready.options
        if claims is not None:
            assert self._step_store is not None
            if await self._step_store(request).get_run(run_id=run_input.run_id) is not None:
                return _reused(run_input.run_id)
            options = {**options, "capabilities": [*options["capabilities"], claims]}
        declined = None if refuses else await self._declined(request, run_input)
        if declined is not None:
            return declined
        session = self._session(
            request, ready.run_input, detached=detached, hidden_guides=hidden, **options
        )
        runs = None if refuses else self._owning_store(request)
        owner = session.own(runs, live_runs=self._live_runs)
        if not refuses:
            await self._wake_after(owner, request, run_input.thread_id)
            refused = await self._claim(owner, request, run_input, resumes)
            if refused is not None:
                return refused
        await self._know_visitor(request, run_input.run_id)
        if claims is not None:
            lost = await self._take(claims, owner, request, run_input, runs)
            if lost is not None:
                return _unheld(run_input.thread_id, [lost])
        elif runs is not None and resume_from is not None:
            late = await self._overtaken(request, ready, resume_from, runs)
            if late:
                return _unheld(run_input.thread_id, late)
        if runs is not None and isinstance(request, ASGIRequest):
            self._keep(owner.start(outlives_caller=True))
        stream = session.stream(owner, detached=detached)
        response = StreamingHttpResponse(
            stream if claims is None or runs is not None else claims.until_closed(stream),
            content_type="text/event-stream",
        )
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response

    async def start_queued(
        self,
        request: HttpRequest,
        stored: StoredBrowserInput,
        *,
        timeout: float,
        after_finish: Callable[[RunOutcome], Awaitable[None]] | None = None,
    ) -> RunOwner:
        """Start a queued browser start's kept input on its claim, as its POST would have."""
        store = self._run_store
        assert store is not None
        run_input = _parsed_run_input(json.dumps(stored.body).encode())
        try:
            run_input = await self._with_stopped_results(request, run_input, stored.resume_from)
            ready = await self._ready(
                request, run_input, stored.resume_from, parked=stored.resume_parked
            )
            if isinstance(ready, HttpResponseBase):
                raise LookupError(f"run {run_input.run_id!r} resumes {stored.resume_from!r}")
            if stored.thread_stored and ready.options["conversation"] is None:
                raise LookupError(f"thread {run_input.thread_id!r} was deleted")
            asked = None
            if stored.asked_by is not None:
                asked = _Asked(stored.asked_by, frozenset(stored.asked_calls))
            claims = self._claims(request, run_input.run_id, asked)
            options: dict[str, Any] = ready.options
            if claims is not None:
                options = {**options, "capabilities": [*options["capabilities"], claims]}
            session = self._session(
                request,
                ready.run_input,
                timeout=timeout,
                detached=True,
                hidden_guides=await self._hidden_guides(request),
                **options,
            )
            refuses = ready.refusal is not None
            owner = session.own(None if refuses else store, live_runs=self._live_runs)
            if refuses:
                await give_back(store, run_input.thread_id, run_input.run_id, request=request)
            if after_finish is not None:
                owner.after_finish(after_finish)
            await owner.detach()
            if claims is not None:
                owner.before_finish(claims.give_back)
                lost = await claims.take()
                if lost is not None:
                    raise LookupError(f"another run took the approval of call {lost!r}")
        except BaseException:
            await store.finish(
                run_input.thread_id, run_input.run_id, RunOutcome.ERROR, request=request
            )
            raise
        self._keep(owner.start())
        return owner

    async def _ready(
        self,
        request: HttpRequest,
        run_input: Any,
        resume_from: str | None,
        *,
        parked: bool,
    ) -> _Ready | HttpResponseBase:
        """What a run's session is built from, its thread first to see a delete; or a refusal."""
        if self._config.a2ui_enabled:
            run_input = with_a2ui_action(run_input)
        run_input, a2ui = self._a2ui_run(run_input)
        self._preflight_identifiers(request, run_input, resume_from)
        stored = await self._stored_conversation(request, run_input.thread_id)
        prepared = await self._prepare_run(request, run_input, resume_from, parked=parked)
        if isinstance(prepared, HttpResponseBase):
            return prepared
        message_history, source_messages, goes_on_from = prepared
        if await self._lost_its_chain(stored, run_input.thread_id) or (
            stored is None
            and await self._answers_a_lost_thread(request, run_input, parked, message_history)
        ):
            body = {"error": "that thread cannot be run", "thread_id": run_input.thread_id}
            return JsonResponse(body, status=409)
        lineage = self.child_capabilities(stored, user_joined=True)
        stored_messages, stored_by = None, None
        if message_history is None:
            run_input = _marked_by_server(run_input, stored)
            stored_messages = []
            if stored is not None:
                stored_messages, stored_by = await self._left_in(request, stored)
            starts = () if stored_by is None else stored_by.starts
            shown = stored_messages[shown_from(stored_messages, run_input.messages, starts) :]
            if not shown and stored_by is not None and stored_by.began:
                read = await self._read_by(request, stored_by.run_id, interrupted=True)
                stored_by = replace(stored_by, history=tuple(read or ()))
            unshown = unshown_ids(shown, run_input.messages)
            own = without_lone_answers(shown, run_input.messages)
            own = [message for message in own if message.id not in unshown]
        else:
            if source_messages:
                message_history = without_cleaned_files(message_history, source_messages)
            row = source_messages or []
            lent = lend_sent_by_tool(lend_named_by_server(run_input.messages, row), row)
            run_input = run_input.model_copy(update={"messages": lent})
        if message_history is not None:
            own = source_messages or []
            own = [] if _lacks_answers(run_input.messages, own) else own
        messages = with_server_files(run_input.messages, own)
        if message_history is not None:
            messages = _after_cleaned_file(messages)
        run_input = run_input.model_copy(update={"messages": messages})
        options = {
            "resume_from": resume_from,
            "a2ui": a2ui,
            "message_history": message_history,
            "source_messages": source_messages,
            "goes_on_from": goes_on_from,
            "stored_messages": stored_messages,
            "stored_by": stored_by,
            "capabilities": lineage,
            "offered_before": _stored_offered(stored),
            "writes_routines": not _in_a_child(stored),
            "conversation": stored,
            "thread_stored": await stored_for_caller(self._conversation_store, stored, request),
        }
        return _Ready(run_input, options, self._config.preserve_file_data)

    async def _hidden_guides(self, request: HttpRequest) -> frozenset[str]:
        """The guides ``guide_visible`` hides from this caller, asked off the event loop."""
        if self._guide_visible is None or not self._guides:
            return frozenset()
        visible, guides = self._guide_visible, self._guides

        def hidden() -> frozenset[str]:
            return frozenset(guide.name for guide in guides if not visible(request, guide))

        return await sync_to_async(hidden, thread_sensitive=True)()

    async def _enqueue(
        self,
        request: HttpRequest,
        run_input: Any,
        stored: StoredBrowserInput,
        resumes: str | None,
    ) -> HttpResponseBase:
        assert self._queued is not None
        thread_id, run_id = run_input.thread_id, run_input.run_id
        try:
            await self._queued.enqueue(request, thread_id, run_id, stored, resumes=resumes)
        except RunIdReusedError:
            return _reused(run_id)
        except RunNotParkedError as error:
            return _not_parked(thread_id, error)
        except ThreadBusyError as error:
            return _busy(thread_id, error.run_id)
        except Exception as error:
            if not is_permission_refusal(error):
                raise
            return JsonResponse({"error": "the spec refuses that run"}, status=403)
        return JsonResponse({"thread_id": thread_id, "run_id": run_id})

    async def start_headless(
        self,
        request: HttpRequest,
        run_input: Any,
        *,
        timeout: float,
        prepare: Callable[
            [Any], Awaitable[tuple[Any, Sequence[Any]] | tuple[Any, Sequence[Any], bool]]
        ],
        capabilities: Sequence[Any] = (),
        adopt: bool = False,
        answers: Mapping[str, str] | None = None,
        parent_run_id: str | None = None,
        after_finish: Callable[[RunOutcome], Awaitable[None]] | None = None,
        outlives_caller: bool = False,
    ) -> RunOwner:
        """Claim the thread (``adopt``: it is already held), ``prepare`` the input, then start.

        ``prepare`` answers the input, capabilities and, if it knows, whether the thread is stored.
        """
        self._preflight_identifiers(request, run_input, None)
        store = self._run_store
        assert store is not None
        thread_id, run_id = run_input.thread_id, run_input.run_id
        parked = False
        if not adopt:
            parked = await claim_headless(
                store,
                thread_id,
                run_id,
                request=request,
                lease=RUN_LEASE,
                answers=answers,
                admit=self.admit_headless,
            )
        try:
            answer = await prepare(run_input)
            run_input, prepared, thread_stored = (*answer, False) if len(answer) == 2 else answer
            run_input, a2ui = await self._headless_a2ui(request, run_input)
            capabilities = [*prepared, *capabilities]
            hidden = await self._hidden_guides(request)
            stored = await self._stored_conversation(request, thread_id)
            mark = None if stored is None else split_saved_run(read_row(stored))[1]
            deferred = None if answers is None else DeferredToolResults(calls=dict(answers))
            session = self._session(
                request,
                run_input,
                a2ui=a2ui,
                timeout=timeout,
                capabilities=capabilities,
                deferred_tool_results=deferred,
                parent_run_id=parent_run_id,
                hidden_guides=hidden,
                offered_before=_stored_offered(stored),
                stored_by=RunThread.recorded(mark),
                conversation=stored,
                thread_stored=thread_stored,
            )
            owner = session.own(store, live_runs=self._live_runs)
            if after_finish is not None:
                owner.after_finish(after_finish)
            await owner.detach()
        except BaseException:
            if parked:
                await give_back(store, thread_id, run_id, request=request)
            else:
                await store.finish(thread_id, run_id, RunOutcome.ERROR, request=request)
            raise
        self._keep(owner.start(outlives_caller=outlives_caller))
        return owner

    def _session(
        self,
        request: HttpRequest,
        run_input: Any,
        *,
        resume_from: str | None = None,
        a2ui: Sequence[Any] = (),
        message_history: list[Any] | None = None,
        source_messages: list[Message] | None = None,
        goes_on_from: RunThread | None = None,
        stored_messages: list[Message] | None = None,
        stored_by: RunThread | None = None,
        timeout: float | None = None,
        capabilities: Sequence[Any] = (),
        deferred_tool_results: DeferredToolResults | None = None,
        detached: bool = True,
        parent_run_id: str | None = None,
        hidden_guides: frozenset[str] = frozenset(),
        offered_before: Sequence[str] = (),
        writes_routines: bool = False,
        conversation: Conversation | None = None,
        thread_stored: bool = False,
    ) -> AgentSession:
        client_tools = [tool.name for tool in run_input.tools]
        connectors = self._run_connectors(request, client_tools)
        deps = self._build_deps(request)
        routines = self._routine_tools(deps) if writes_routines else None
        guides = self._run_guides(
            request, run_input, a2ui, message_history, hidden_guides, routines
        )
        return AgentSession(
            self._agent(),
            run_input,
            request,
            model=self._run_model(request),
            instructions=self._run_instructions(request),
            toolsets=[
                *self._run_toolsets(request),
                *a2ui,
                *self._widget_toolsets(request, run_input, message_history, writes_routines),
                *self._connector_toolsets(connectors),
                *_beside_client_tools(routines, client_tools),
            ],
            capabilities=[
                *self._run_capabilities(request, run_input, resume_from),
                *capabilities,
                *([] if guides is None else [guides]),
            ],
            deps=deps,
            audit_logger=self._resolve_audit_logger(),
            config=self._config,
            conversation_store=self._conversation_store,
            message_history=message_history,
            source_messages=source_messages,
            goes_on_from=goes_on_from,
            stored_messages=stored_messages,
            stored_by=stored_by,
            thread_stored=thread_stored,
            timeout=timeout,
            deferred_tool_results=deferred_tool_results,
            park=self._park_run(run_input, detached, connectors),
            parent_run_id=resume_from if parent_run_id is None else parent_run_id,
            connector_calls=None if connectors is None else connectors.calls,
            connector_views=None if connectors is None else connectors.views,
            connector_needs_connect=None if connectors is None else connectors.needs_connect,
            guide_instructions="" if guides is None else guides.loaded_instructions(),
            guide_selection=None if guides is None else guides.selection,
            guides_offered=self._offered_names(guides),
            offered_before=offered_before,
            persist_partial=self._persists_partial(request),
            mentions=self._mentions,
            act=self._acting(request, run_input.thread_id, conversation),
        )

    def _acting(
        self, request: HttpRequest, thread_id: str, built_for: Conversation | None
    ) -> Callable[[AgentDeps], Awaitable[AgentDeps]] | None:
        """Whom a run acts as, read again once it holds the thread it was ``built_for``."""
        if not self._looks_up_chains:
            return None

        async def act(deps: AgentDeps) -> AgentDeps:
            stored = await self._stored_conversation(request, thread_id)
            # Deleted since it was checked: with no chain left, it would run as the person.
            deleted = stored is None and bool(_chain(built_for))
            if deleted or await self._lost_its_chain(stored, thread_id):
                raise WorkItemThreadError(thread_id)
            if _chain(stored) != _chain(built_for):
                raise RuntimeError(f"thread {thread_id!r} got another chain as its run began")
            if stored is None or not _chain(stored):
                return deps
            assert self._agent_id is not None and self._inbound_queue is not None
            return await act_as_stored_chain(
                deps,
                stored,
                agent_id=self._agent_id,
                queue=self._inbound_queue,
                principals=self._chain_principals(),
            )

        return act

    @property
    def _looks_up_chains(self) -> bool:
        return self._work_items is not None or self._acting_routines is not None

    def _chain_principals(self) -> Any:
        """The resolvers a chain's links are looked up with, a work item model's own first."""
        if self._work_items is not None:
            return self._work_items.principal_resolvers()
        from django_spec_agents.named_agents.named_agent_principals import named_agent_principals  # noqa: PLC0415 - the [specs] extra

        return named_agent_principals(self._acting_routines.named_agent_model())

    async def refuse_work_item_thread(self, request: HttpRequest, thread_id: str) -> None:
        """Raise ``WorkItemThreadError`` for a thread `_lost_its_chain` finds."""
        if self._looks_up_chains and await self._lost_its_chain(
            await self._stored_conversation(request, thread_id), thread_id
        ):
            raise WorkItemThreadError(thread_id)

    async def _lost_its_chain(self, stored: Conversation | None, thread_id: str) -> bool:
        """An agent's thread with no chain; one kept without predates its routine's actor."""
        if _unlinked(stored) and await _written(self._work_items, thread_id=thread_id):
            return True
        return stored is None and await _written(
            self._acting_routines, ~Q(actor=""), last_thread_id=thread_id
        )

    async def _answers_a_lost_thread(
        self,
        request: HttpRequest,
        run_input: Any,
        parked: bool,
        history: list[Any] | None = None,
    ) -> bool:
        """Whether a deleted thread's parked call is answered: its limits went with the thread."""
        kept = not isinstance(self._conversation_store, NullConversationStore)
        if self._inbound_queue is None or not kept:
            return False
        runs = self._owning_store(request)
        if parked or runs is None or not answered_calls(run_input):
            return parked
        if not _asked_in(history or []).isdisjoint(answered_calls(run_input)):
            return True
        thread_id = run_input.thread_id
        state = await runs.get(thread_id, request=request)
        if state is not None and state.status is ThreadRunStatus.WAITING:
            return True
        answered = _resumed_calls(run_input)
        _, held = await self._given_back(request, thread_id, answered)
        return not answered.isdisjoint(call.tool_call_id for call in held)

    def _persists_partial(self, request: HttpRequest) -> bool:
        """Whether a run that does not complete saves its partial exchange."""
        return True

    def _park_run(self, run_input: Any, detached: bool, connectors: Any) -> ParkRun:
        """What parks this run; a connected client answers its own tools' calls."""
        return ParkRun(
            guard=ToolGuard(self._registry, config=self._config.tool_guard),
            prompts=self._config.approval_prompts,
            client_tools=() if detached else [t.name for t in run_input.tools],
            connector_calls=None if connectors is None else connectors.calls,
        )

    def child_capabilities(
        self, conversation: Conversation | None, *, user_joined: bool = False
    ) -> list[Any]:
        """What a run of a child's or a chain's thread composes, rebuilt from its lineage."""
        if conversation is None or conversation.lineage is None or not _in_a_child(conversation):
            return []
        if self._agent_id is None or self._inbound_queue is None:
            raise ImproperlyConfigured(
                f"thread {conversation.thread_id!r} is a child session or acts as a chain, and "
                "a run of it needs its mount's id= and inbound_queue= to keep its bounds"
            )
        self.check_chain(conversation.lineage)
        return child_lineage_for(
            conversation,
            agent_id=self._agent_id,
            owner=conversation.owner_id or "",
            queue=self._inbound_queue,
            spend=self._child_spend,
            user_joined=user_joined,
        )

    def check_chain(self, lineage: ChildLineageRecord) -> None:
        """Refuse a lineage with a chain on a mount with nothing to look its links up with."""
        if lineage.chain and not self._looks_up_chains:
            raise ImproperlyConfigured(
                f"mount {self._agent_id!r} has no work_items=, and no routine_model= with a "
                "named_agent_model(), so it cannot run a thread that acts as a named agent"
            )

    async def _stored_conversation(
        self, request: HttpRequest, thread_id: str
    ) -> Conversation | None:
        if isinstance(self._conversation_store, NullConversationStore):
            return None
        try:
            return await self._conversation_store.load(thread_id, request=request)
        except AnonymousOperationError:
            return None

    @property
    def live_runs(self) -> LiveRuns | None:
        """The runs this view owns, for a reattach to follow; ``None`` with live reattach off."""
        return self._live_runs

    def _owning_store(self, request: HttpRequest) -> RunStore | None:
        """The run store this request's run is owned through; none for an anonymous run."""
        if self._run_store is None or owner_id_for(request) is None:
            return None
        return self._run_store

    async def _claim(
        self, owner: RunOwner, request: HttpRequest, run_input: Any, resumes: str | None
    ) -> HttpResponseBase | None:
        """Claim a store-backed run's thread, or the 409 that says why it cannot."""
        if self._owning_store(request) is None:
            return None
        try:
            claim = await owner.claim(resumes=resumes)
        except RunIdReusedError:
            return _reused(run_input.run_id)
        except RunNotParkedError as error:
            return _not_parked(run_input.thread_id, error)
        if not claim.claimed:
            return _busy(run_input.thread_id, claim.active_run_id)
        return None

    async def _take(
        self,
        claims: ClaimedApprovals,
        owner: RunOwner,
        request: HttpRequest,
        run_input: Any,
        runs: RunStore | None,
    ) -> str | None:
        """The answer another request holds, if any: the thread is then as it was before."""
        if runs is None:
            return await claims.take()
        owner.before_finish(claims.give_back)
        lost: str | None = None
        taken = False
        try:
            lost = await claims.take()
            taken = lost is None
        finally:
            if not taken:
                await give_back(runs, run_input.thread_id, run_input.run_id, request=request)
        return lost

    async def _overtaken(
        self, request: HttpRequest, ready: _Ready, asked_by: str, runs: RunStore
    ) -> list[str]:
        """Questions another run answered first; with no wait recorded, the claim let this in."""
        history, run_input = ready.options["message_history"], ready.run_input
        calls = sorted(_asked_in(history) & _pending(history))
        if not calls:
            return []
        assert self._step_store is not None
        overtaken = True
        try:
            steps = self._step_store(request)
            overtaken = await replied_since(steps, run_input.thread_id, asked_by)
        finally:
            if overtaken:
                await give_back(runs, run_input.thread_id, run_input.run_id, request=request)
        return calls if overtaken else []

    async def _resumed_calls_of(
        self, run_id: str, request: HttpRequest, run_input: Any
    ) -> _Asked | HttpResponseBase:
        """The calls of ``run_id`` that a resume answers while the thread is idle, or a refusal."""
        runs, thread_id = self._owning_store(request), run_input.thread_id
        state = None if runs is None else await runs.get(thread_id, request=request)
        if state is not None and state.active_run_id is not None:
            return _busy(thread_id, state.active_run_id)
        assert self._step_store is not None
        answered = _resumed_calls(run_input)
        ran = await ran_since(self._step_store(request), thread_id, run_id, answered)
        return _unheld(thread_id, ran) if ran else _Asked(run_id, frozenset(answered))

    async def _given_back(
        self, request: HttpRequest, thread_id: str, answered: Collection[str]
    ) -> tuple[str | None, list[ToolCallPart]]:
        runs = self._owning_store(request)
        state = None if runs is None else await runs.get(thread_id, request=request)
        if state is None or self._step_store is None:
            return None, []
        if answered and not self._hands_out(request):
            return None, []
        asked_by, held = await held_approvals(self._step_store(request), thread_id, answered)
        # With no run since the one that asked, none is given back, unless no park was recorded.
        if asked_by == state.last_run_id and not await self._was_killed(request, state):
            return None, []
        return asked_by, held

    async def _was_killed(self, request: HttpRequest, state: ThreadRunState) -> bool:
        """Whether no end of the last run was recorded, and its thread was not deleted since."""
        if state.reason is not RunEndReason.INTERRUPTED:
            return False
        store = self._conversation_store
        return isinstance(store, NullConversationStore) or await store.exists(
            state.thread_id, request=request
        )

    def _hands_out(self, request: HttpRequest) -> bool:
        """Whether the step store hands an approval to one run, which it may not be able to."""
        steps = None if self._step_store is None else self._step_store(request)
        return callable(getattr(steps, "claim_approval", None))

    async def _wake_after(self, owner: RunOwner, request: HttpRequest, thread_id: str) -> None:
        """Wake the thread for mail its run missed; under WSGI the loop ends before it could."""
        stored = self._owning_store(request) is not None and isinstance(request, ASGIRequest)
        if self._waker is None or not stored:
            return
        try:
            wake = await self._waker(request, thread_id)
        except Exception:
            _logger.exception("django-ag-ui: could not read the inbox of thread %s", thread_id)
            return
        if wake is not None:
            owner.after_finish(wake)

    def _detaches(self, request: HttpRequest, run_input: Any) -> bool:
        """Whether the client asked this run to outlive its connection, and it can."""
        forwarded = run_input.forwarded_props
        asked = isinstance(forwarded, dict) and forwarded.get(DETACH_PROP) is True
        can = self._owning_store(request) is not None and bool(self._config.run_timeout_seconds)
        return asked and can

    def _keep(self, task: asyncio.Task[Any]) -> None:
        """Hold the owner's task until it ends; the loop keeps only a weak reference."""
        self._owners.add(task)
        task.add_done_callback(self._owners.discard)

    async def _prepare_run(
        self,
        request: HttpRequest,
        run_input: Any,
        resume_from: str | None,
        *,
        parked: bool,
    ) -> tuple[list[Any] | None, list[Message] | None, RunThread | None] | HttpResponseBase:
        """Load what a resume seeds the run with."""
        if resume_from is None:
            return None, None, None
        loaded = await self._load_resume_history(request, run_input, resume_from, parked=parked)
        if loaded is None:
            holder = await self._holder(request, run_input)
            if holder is not None:
                return _busy(run_input.thread_id, holder)
            return JsonResponse({"error": "no resumable run", "run_id": resume_from}, status=404)
        message_history, source_thread_id = loaded
        if await self._would_overwrite_another_thread(
            request, source_thread_id, run_input.thread_id
        ):
            return JsonResponse(
                {
                    "error": "resuming that run would overwrite this thread",
                    "run_id": resume_from,
                    "thread_id": run_input.thread_id,
                },
                status=409,
            )
        row, mark = await self._source_messages(request, source_thread_id)
        left = await self._run_thread(request, resume_from, source_thread_id, row, mark)
        if mark is not None:
            starts = (*left.starts, *mark.starts)
            left = replace(left, changed=mark.changed, starts=starts)
        return message_history, row, left

    async def _holder(self, request: HttpRequest, run_input: Any) -> str | None:
        """The run that holds the thread of an answer: it may yet store the call it asked."""
        runs = self._owning_store(request)
        if runs is None or not answered_calls(run_input):
            return None
        state = await runs.get(run_input.thread_id, request=request)
        return None if state is None else state.active_run_id

    async def _run_thread(
        self,
        request: HttpRequest,
        run_id: str,
        thread_id: str | None,
        row: list[Message] | None,
        mark: SavedRunMark | None,
    ) -> RunThread:
        """What the stores say of the thread ``run_id`` left, and of the one it began on."""
        marked = row is not None and mark is not None and mark.run_id == run_id
        if row is not None and mark is not None and marked and not mark.began:
            return RunThread(run_id, tuple(row), saved=True)
        runs = self._owning_store(request)
        events = []
        if runs is not None and not isinstance(self._conversation_store, NullConversationStore):
            events = [e.event for e in await runs.read(run_id, request=request)]
        steps = logged_steps(events) if events else None
        if row is not None and mark is not None and marked:
            return RunThread(run_id, tuple(row), True, steps, asked=mark.asked)
        started = logged_start(events)
        copy = next((e["value"] for e in events if ThreadBeforeRun.is_entry(e)), None)
        ended = any(e["type"] in ("RUN_FINISHED", "RUN_ERROR") for e in events)
        if row is None and ended or started and started.thread_id != thread_id:
            copy = None
        queued = next((e["value"].get("input") for e in events if is_queued_input(e)), None)
        given = started if queued is None else RunAgentInput.model_validate(queued)
        sent = tuple(given.messages) if given and not (row is None and ended) else ()
        sent = tuple(lend_named_by_server(sent, row or []))
        asked = () if ended else tuple(m.id for m in sent)
        held = tuple(row) if row is not None and (mark is None or not mark.is_last) else None
        parent = next((e.get("parentRunId") for e in events if e["type"] == "RUN_STARTED"), None)
        starts = start_in_log(copy, sent) if parent is None and copy is not None else ()
        return RunThread(run_id, held, False, steps, copy, asked, sent=sent, starts=starts)

    async def _left_in(
        self, request: HttpRequest, stored: Conversation
    ) -> tuple[list[Message], RunThread | None]:
        """``stored``'s row, with the logged steps of a run that never ended, and that run."""
        row, mark = split_saved_run(read_row(stored))
        runs = self._owning_store(request)
        run = RunThread.recorded(mark)
        if run is None or not run.began:
            return row, run
        run = replace(run, messages=tuple(row))
        if runs is None:
            return row, run
        logged = logged_steps([e.event for e in await runs.read(run.run_id, request=request)])
        steps = steps_of(logged, [], waiting=frozenset(), told=[])
        return [*row, *steps], replace(run, transcript=logged)

    def _preflight_identifiers(
        self, request: HttpRequest, run_input: Any, resume_from: str | None
    ) -> None:
        """Raise ``IdentifierTooLongError`` before the stream opens, for a store that checks."""
        preflight_identifiers(self._conversation_store, thread_id=run_input.thread_id)
        preflight_identifiers(
            self._owning_store(request), thread_id=run_input.thread_id, run_id=run_input.run_id
        )
        if self._step_store is not None:
            preflight_identifiers(
                self._step_store(request),
                run_id=run_input.run_id,
                conversation_id=run_input.thread_id,
                parent_run_id=resume_from,
            )

    def _build_deps(self, request: HttpRequest) -> AgentDeps:
        """The per-run dependencies handed to the agent as ``ctx.deps``."""
        if self._deps_factory is not None:
            return self._deps_factory(request)
        return AgentDeps(
            user=getattr(request, "user", None),
            ip_address=request.META.get("REMOTE_ADDR"),
            call_context={"request": request},
        )

    def _agent(self) -> Agent[AgentDeps, Any]:
        """This endpoint's agent, built once and reused by every run."""
        if self._built_agent is None:
            self._built_agent = self._build_agent()
        return self._built_agent

    def _build_agent(self) -> Agent[AgentDeps, Any]:
        """Construct this endpoint's agent — see ``_agent`` for the reuse."""
        config = self._config
        if self._agent_factory is not None:
            return self._agent_factory(self._registry, config)
        capabilities = list(self._capabilities or [])
        capabilities += self._spec_capabilities(self._service_specs, self._claimed_names())
        return build_agent(
            self._registry,
            AgentConfig(
                model=self._resolve_model(),
                instructions=None,
                audit_logger=self._resolve_audit_logger(),
                model_settings=config.model_settings,
                retries=config.retries,
                toolsets=list(self._toolsets or []),
                capabilities=capabilities,
                tool_guard=config.tool_guard,
                tool_failure=config.tool_failure,
            ),
        )

    def _registry_names(self) -> set[str]:
        """The ``@tool`` registry's own names — the first claim in the precedence."""
        return {binding.spec.name for binding in self._registry}

    def _claimed_names(self) -> set[str]:
        """Tool names already spoken for, in ``build_tool_catalog``'s precedence."""
        seen = self._registry_names()
        if self._mcp_server is not None:
            seen.update(binding.name for binding in self._mcp_server.tools.all())
        return seen

    def viewer_tools(self, request: HttpRequest, client_tools: Iterable[str]) -> WidgetTools:
        """What a run of this caller's would call tools with, for a call no run makes."""
        resolved = self._run_connectors(request, client_tools, stamps=False)
        connectors = self._connector_toolsets(resolved)
        agent = self._agent()
        return WidgetTools(
            toolsets=[*agent.toolsets, *self._run_toolsets(request), *connectors],
            capabilities=[agent.root_capability],
            deps=self._build_deps(request),
            guard=ToolGuard(self._registry, config=self._config.tool_guard),
            audit_logger=self._resolve_audit_logger(),
            prompts=self._config.approval_prompts,
        )

    def require_recipe_model(self) -> None:
        """Refuse a widgets mount with no model to write recipes with, when it is built."""
        if self._config.widget_compiler_model is None and self._model_for_request is None:
            self._resolve_model()

    def recipe_model(self, request: HttpRequest) -> Any:
        """The model that writes widget recipes: its own setting, or the one this caller runs on."""
        configured = self._config.widget_compiler_model
        if configured is not None:
            return self._resolve_model_value(configured)
        chosen = self._run_model(request)
        return self._resolve_model() if chosen is None else chosen

    def _host_tool_names(self) -> set[str]:
        """Every tool name the host already offers: registry, MCP, specs and function toolsets."""
        names = self._claimed_names() | set(self._service_specs or {})
        for toolset in self._agent().toolsets:
            if isinstance(toolset, FunctionToolset):
                names.update(toolset.tools)
        return names

    def _declared_tool_names(self) -> set[str]:
        """``_host_tool_names`` without building the agent (and its model) unless a factory must."""
        if self._agent_factory is not None:
            return self._host_tool_names()
        return self._configured_tool_names()

    def _configured_tool_names(self) -> set[str]:
        names = self._claimed_names() | set(self._service_specs or {})
        for toolset in self._toolsets or ():
            if isinstance(toolset, FunctionToolset):
                names.update(toolset.tools)
        return names

    def _a2ui_run(self, run_input: Any) -> tuple[Any, list[Any]]:
        """The run's ``render_a2ui`` toolset, and the input without a client tool it replaces."""
        if not self._offers_a2ui():
            return run_input, []
        toolset = build_a2ui_toolset(run_input)
        if toolset is None:
            return run_input, []
        kept = [tool for tool in run_input.tools if tool.name != A2UI_RENDER_TOOL_NAME]
        return run_input.model_copy(update={"tools": kept}), [toolset]

    def _offers_a2ui(self) -> bool:
        return self._config.a2ui_enabled and A2UI_RENDER_TOOL_NAME not in self._host_tool_names()

    async def _headless_a2ui(self, request: HttpRequest, run_input: Any) -> tuple[Any, list[Any]]:
        """``_a2ui_run`` for a run no page posted, on the mount's catalog unless it brings one."""
        catalog = self._config.a2ui_catalog
        if self._offers_a2ui() and posted_a2ui_catalog(run_input) is None:
            if callable(catalog):
                catalog = await sync_to_async(catalog, thread_sensitive=True)(request)
            if catalog is not None:
                run_input = with_a2ui_catalog(run_input, catalog)
        return self._a2ui_run(run_input)

    def _check_a2ui_catalog(self) -> None:
        """Refuse a catalog no run could use, and say once when headless runs have none."""
        catalog = self._config.a2ui_catalog
        if catalog is not None and not callable(catalog):
            dump_a2ui_catalog(catalog)
        if self._config.a2ui_enabled and catalog is None and self._run_store is not None:
            _logger.warning(
                "A2UI is enabled on mount %r without a2ui_catalog=, so its headless runs "
                "(routines, child sessions) cannot draw a surface",
                self._agent_id,
            )

    def _run_toolsets(self, request: HttpRequest) -> list[Any]:
        """The request-bound toolsets this run adds to the agent's own."""
        seen = self._registry_names()
        toolsets = self._mcp_toolsets(request, seen)
        seen.update(self._service_specs or {})
        toolsets += self._attachment_toolsets(self._attachment_store, request, seen)
        return toolsets

    def _widget_toolsets(
        self, request: HttpRequest, run_input: Any, message_history: Any, updates: bool
    ) -> list[Any]:
        """`test_a_mount_without_...`, `..._already_calls_...` and `..._offered_only_...`."""
        if self._widget_toolset is None:
            return []
        toolset = self._widget_toolset(request, run_input, message_history, updates)
        if toolset is None:
            return []
        for name in self._host_tool_names() | {tool.name for tool in run_input.tools}:
            toolset.tools.pop(name, None)
        return [toolset]

    def _routine_tools(self, deps: Any) -> FunctionToolset[Any] | None:
        if self._routine_toolset is None:
            return None
        request = getattr(deps, "call_context", {}).get("request")
        if not isinstance(request, HttpRequest):
            raise ImproperlyConfigured(
                "AGUIServer(routine_authoring=True) reads the run's request from "
                "deps.call_context['request']; a deps_factory must put it there"
            )
        return self._routine_toolset(request)

    def _run_connectors(
        self, request: HttpRequest, client_tools: Iterable[str], *, stamps: bool = True
    ) -> Any:
        if self._connectors is None:
            return None
        from django_ag_ui.connectors.run_connectors import RunConnectors  # noqa: PLC0415 - needs the app registry

        claimed = self._host_tool_names() | {"read_attachment", A2UI_RENDER_TOOL_NAME}
        if self._widget_toolset is not None:
            claimed |= {"read_widget", "update_widget"}
        claimed.update(client_tools)
        return RunConnectors(self._connectors, request, claimed, stamps)

    def _run_guides(
        self,
        request: HttpRequest,
        run_input: Any,
        a2ui: Sequence[Any],
        history: list[Any] | None,
        hidden: frozenset[str],
        routines: FunctionToolset[Any] | None,
    ) -> Any:
        if not self._guides:
            return None
        from django_spec_agents.guides import DEFAULT_GUIDE_BUDGET, Guides  # noqa: PLC0415 - needs the app registry

        names = self._host_tool_names() | {tool.name for tool in run_input.tools}
        if not isinstance(self._attachment_store, NullAttachmentStore | None):
            names.add("read_attachment")
        if a2ui:
            names.add(A2UI_RENDER_TOOL_NAME)
        if routines is not None:
            names.update(routines.tools)
        budget = DEFAULT_GUIDE_BUDGET if self._guide_budget is None else self._guide_budget
        if history is None:
            history = AGUIAdapter.load_messages(run_input.messages)
        guides = Guides(
            self._guides,
            request,
            tool_names=names,
            route=place_route_id(run_input),
            visible=lambda _request, guide: guide.name not in hidden,
            budget=budget,
            kept=kept_guides(history, [guide.name for guide in self._guides]),
        )
        _log_selection(run_input, guides.selection)
        return guides

    def _offered_names(self, guides: Any) -> list[str]:
        if guides is None:
            return []
        offered = {g.name for g in [*guides.selection.loaded, *guides.selection.catalog]}
        return [guide.name for guide in self._guides if guide.name in offered]

    @staticmethod
    def _connector_toolsets(connectors: Any) -> list[Any]:
        return [] if connectors is None else [connectors.toolset()]

    def _run_capabilities(
        self, request: HttpRequest, run_input: Any, resume_from: str | None
    ) -> list[Any]:
        """The run-bound capabilities: step persistence, keyed on *this* run, and what it edits."""
        edited = edited_arguments(run_input.resume or ())
        return [
            *self._step_persistence_capabilities(request, run_input, resume_from),
            *([KeepEditedArguments(edited)] if edited else []),
        ]

    def _run_model(self, request: HttpRequest) -> Any:
        """This request's model, or ``None`` to use the endpoint's own."""
        if self._model_for_request is None:
            return None
        return self._resolve_model_value(self._model_for_request(request))

    def _run_instructions(self, request: HttpRequest) -> str:
        """This request's instructions — always supplied, never on the agent."""
        if self._instructions_for_request is not None:
            return self._instructions_for_request(request)
        return self._resolve_instructions()

    def _mcp_toolsets(self, request: HttpRequest, seen: set[str]) -> list[Any]:
        """Build the per-request MCP bridge, or ``[]`` when no server is configured."""
        server = self._mcp_server
        if server is None:
            return []
        toolset = build_mcp_bridge(server, request, exclude_names=seen)
        seen.update(binding.name for binding in server.tools.all())
        return [toolset]

    def _spec_capabilities(self, specs: dict[str, Any] | None, seen: set[str]) -> list[Any]:
        """Build the spec tools' `SpecCapability`, or `[]` when unset."""
        if self._spec_capability is not None:
            seen.update(specs or {})
            return [self._spec_capability]
        if specs is None:
            return []
        from django_spec_agents.integrations.build_spec_capability import build_spec_capability  # noqa: PLC0415 - optional dependency

        capability = build_spec_capability(
            self._spec_source if self._spec_source is not None else specs,
            exclude_names=frozenset(seen),
            docstring_descriptions=self._spec_docstring_descriptions,
        )
        seen.update(specs)
        return [capability]

    def _step_persistence_capabilities(
        self, request: HttpRequest, run_input: Any, resume_from: str | None = None
    ) -> list[Any]:
        """Build the per-request harness ``StepPersistence`` capability, or ``[]``."""
        if self._step_store is None:
            return []
        from pydantic_ai_harness.step_persistence import StepPersistence  # noqa: PLC0415 - optional dependency

        return [
            StepPersistence(
                store=self._step_store(request),
                run_id=run_input.run_id,
                parent_run_id=resume_from,
            )
        ]

    async def _load_resume_history(
        self, request: HttpRequest, run_input: Any, resume_from: str, *, parked: bool
    ) -> tuple[list[Any], str | None] | None:
        """Load a prior run's snapshot and thread; its open end if ``parked`` or answered here."""
        if self._step_store is None:
            return None
        store = self._step_store(request)
        history = None if parked else await self._answered(request, store, run_input, resume_from)
        if history is None:
            history = await self._read_by(request, resume_from, interrupted=parked)
        files = self._config.preserve_file_data
        if history is None or _answers_past_request(run_input, history, resume_from, files=files):
            return None
        return history, await self._source_thread_id(store, resume_from)

    async def _read_by(
        self, request: HttpRequest, run_id: str, *, interrupted: bool
    ) -> list[Any] | None:
        """The last history a run's model read that can go on, its open end if ``interrupted``."""
        if self._step_store is None:
            return None
        from pydantic_ai_harness.step_persistence import continue_run  # noqa: PLC0415 - optional dependency

        store = self._step_store(request)
        try:
            return list(await continue_run(store, run_id=run_id, include_interrupted=interrupted))
        except LookupError:
            return None

    async def _answered(
        self, request: HttpRequest, store: Any, run_input: Any, resume_from: str
    ) -> list[Any] | None:
        """The open end of a run not parked, if ``run_input`` loads and answers its calls."""
        if not answered_calls(run_input) or uncalled_results(run_input, resumes=True):
            return None
        claims = self._owning_store(request) is not None
        if claims:
            answered = _resumed_calls(run_input)
            asked_by, _ = await self._given_back(request, run_input.thread_id, answered)
            claims = asked_by != resume_from
        return await held_history(store, run_input, run_id=resume_from, claims=claims)

    def _invalid_answers(self, run_input: Any) -> HttpResponseBase | None:
        """A ``400`` for answers no run can take; of two unlike, Pydantic AI 2.69 runs the last."""
        answers: dict[str, Any] = {}
        ids: list[str] = []
        for entry in run_input.resume or ():
            alone = run_input.model_copy(update={"resume": [entry]})
            interrupt_id = entry.interrupt_id
            try:
                answer = AGUIAdapter(self._agent(), alone).deferred_tool_results
            except UserError:
                ids.append(interrupt_id)
                continue
            if answers.setdefault(interrupt_id, answer) != answer:
                ids.append(interrupt_id)
        if not ids:
            return None
        error = "an answer in resume is not valid, or an interruptId has two different answers"
        body = {"error": error, "interrupt_ids": list(dict.fromkeys(ids))}
        return JsonResponse({**body, "thread_id": run_input.thread_id}, status=400)

    async def _left_open(
        self, request: HttpRequest, run_input: Any, *, parked: bool
    ) -> HttpResponseBase | None:
        """A ``400`` for an answer leaving some of the thread's parked calls open."""
        runs, answered = self._owning_store(request), answered_calls(run_input)
        if runs is None or not (parked or answered):
            return None
        state = await runs.get(run_input.thread_id, request=request)
        unanswered = left_open(state, answered, answering=parked)
        if not unanswered:
            return None
        body = {"error": "the answer leaves parked calls open", "unanswered": list(unanswered)}
        return JsonResponse({**body, "thread_id": run_input.thread_id}, status=400)

    async def _answers_a_park(self, request: HttpRequest, run_input: Any) -> bool:
        """Whether ``run_input`` answers a call while its thread waits, which only a park takes."""
        runs, answered = self._owning_store(request), answered_calls(run_input)
        if runs is None or not answered:
            return False
        state = await runs.get(run_input.thread_id, request=request)
        waiting = set() if state is None else {call.tool_call_id for call in state.waiting}
        return bool(waiting and (run_input.resume or waiting & answered))

    async def _know_visitor(self, request: HttpRequest, run_id: str) -> None:
        """Have a step store that keys a visitor by session open it while its cookie can be set."""
        if self._step_store is not None and owner_id_for(request) is None:
            await self._step_store(request).get_run(run_id=run_id)

    async def _approved_run(
        self, request: HttpRequest, run_input: Any, history: list[Any] | None
    ) -> tuple[str | None, Any, _Asked | None] | HttpResponseBase:
        """The run approved, its input and what a step store holds of it, or a refusal."""
        approved, runs = approved_calls(run_input), self._owning_store(request)
        denied = _resumed_calls(run_input) - approved
        steps = None if self._step_store is None else self._step_store(request)
        if not (approved or denied) or (runs is None and steps is None):
            return None, run_input, None
        thread_id, held, asked = run_input.thread_id, [], None
        state = None if runs is None else await runs.get(thread_id, request=request)
        if state is not None and state.active_run_id is not None:
            return _busy(thread_id, state.active_run_id)
        posted = open_calls(run_input) if history is None else []
        closed = set[str]()
        if steps is None and parked_run(state) is None:
            closed = await _logged_as_run(denied, runs, state, request)
        elif denied:
            closed = await _closed(denied, run_input, history, state, steps)
        parked, asked_by = parked_run(state), None
        if parked is not None and steps is not None:
            assert state is not None
            waits = {call.tool_call_id for call in state.waiting if call.kind == "approval"}
            asked = _Asked(parked, frozenset(waits & (approved | denied)), parked=True)
        elif runs is None:
            asked_by, held = await held_approvals(steps, thread_id, approved)
        else:
            asked_by, held = await self._given_back(request, thread_id, approved | denied)
        if asked_by is not None:
            holds = {call.tool_call_id for call in held}
            asked = _Asked(asked_by, frozenset(holds & (approved | denied)))
        if not (approved or closed):
            return None, run_input, asked
        if parked is not None:
            assert runs is not None and state is not None
            if history is None:
                held = await parked_approvals(runs, steps, state, request=request)
            else:
                held = waiting_approvals(history, state)
        meant = as_last_held(posted, held)
        unheld = sorted({*unheld_approvals(approved, meant, held), *closed})
        if not unheld:
            named = parked if runs is None else parked or asked_by
            return named, with_held_arguments(run_input, posted, meant), asked
        if owner_id_for(request) is None and not await keeps_runs(
            steps, run_id=run_input.run_id, thread_id=thread_id
        ):
            return None, run_input, None
        return _unheld(thread_id, unheld)

    def _claims(
        self, request: HttpRequest, run_id: str, asked: _Asked | None
    ) -> ClaimedApprovals | None:
        """The claim a step store can take on the answers to ``asked``, if it hands them out."""
        if asked is None or not asked.calls:
            return None
        assert self._step_store is not None
        steps, seconds = self._step_store(request), self._config.run_timeout_seconds
        if not self._hands_out(request):
            return None
        return ClaimedApprovals(
            steps,
            asked_by=asked.by,
            calls=asked.calls,
            run_id=run_id,
            lease=timedelta(seconds=seconds) if seconds else RUN_LEASE,
        )

    async def _resume_parked(
        self, request: HttpRequest, resume_from: str | None, run_input: Any
    ) -> bool:
        """Whether a resume's run is parked, read once, before its claim makes it running."""
        if resume_from is None or self._step_store is None:
            return False
        return await self._parked(request, self._step_store(request), resume_from, run_input)

    async def _parked(self, request: HttpRequest, store: Any, run_id: str, run_input: Any) -> bool:
        """Whether the thread is parked on ``run_id``, or may be settled: its claim then tells."""
        runs, thread_id = self._owning_store(request), run_input.thread_id
        record = await store.get_run(run_id=run_id)
        if runs is None or record is None or record.conversation_id != thread_id:
            return False
        state = await runs.get(thread_id, request=request)
        if parked_run(state) == run_id:
            return True
        if settled_run(runs, state) != run_id:
            return False
        return await answers_its_page_calls(store, run_id, answered_calls(run_input))

    async def _source_thread_id(self, store: Any, resume_from: str) -> str | None:
        """The thread the source run belonged to, or ``None`` where it cannot matter."""
        if isinstance(self._conversation_store, NullConversationStore):
            return None
        record = await store.get_run(run_id=resume_from)
        return None if record is None else record.conversation_id

    async def _source_messages(
        self, request: HttpRequest, source_thread_id: str | None
    ) -> tuple[list[Message] | None, SavedRunMark | None]:
        """The source thread's stored messages, if any, and the run known to have saved them."""
        if source_thread_id is None:
            return None, None
        try:
            conversation = await self._conversation_store.load(source_thread_id, request=request)
        except AnonymousOperationError:
            return None, None
        if conversation is None:
            return None, None
        try:
            return split_saved_run(read_row(conversation))
        except ValidationError:
            return None, None

    async def _would_overwrite_another_thread(
        self, request: HttpRequest, source_thread_id: str | None, thread_id: str
    ) -> bool:
        """Whether seeding ``thread_id`` from that run would destroy what it holds."""
        if source_thread_id is None or source_thread_id == thread_id:
            return False
        return await self._conversation_store.exists(thread_id, request=request)

    async def _with_stopped_results(
        self, request: HttpRequest, run_input: Any, resume_from: str | None
    ) -> Any:
        """A resume with the results the thread was given as its run stopped, as if posted."""
        if resume_from is None or self._step_store is None:
            return run_input
        thread_id = await self._source_thread_id(self._step_store(request), resume_from)
        if thread_id is None:
            return run_input
        stored = await self._stored_conversation(request, thread_id)
        results = stopped_results(stored, resume_from)
        if not results:
            return run_input
        messages = with_stopped_results(run_input.messages, results)
        return run_input.model_copy(update={"messages": messages})

    def _attachment_toolsets(
        self, store: AttachmentStore | None, request: HttpRequest, seen: set[str]
    ) -> list[Any]:
        """Build the per-request ``read_attachment`` toolset, or ``[]`` when off."""
        if store is None or isinstance(store, NullAttachmentStore) or "read_attachment" in seen:
            return []
        seen.add("read_attachment")
        return [build_attachment_toolset(store, request, inline=self._config.attachment_inline)]

    async def _declined(self, request: HttpRequest, run_input: Any) -> HttpResponseBase | None:
        """``before_run``'s refusal; a start its claim would answer 409 is not put to it."""
        if self._before_run is None:
            return None
        runs = self._owning_store(request)
        thread_id, run_id = run_input.thread_id, run_input.run_id
        if runs is not None:
            if await runs.read(run_id, request=request, limit=1):
                return _reused(run_id)
            state = await runs.get(thread_id, request=request)
            if state is not None and state.active_run_id is not None:
                return _busy(thread_id, state.active_run_id)
        ask = sync_to_async(self._before_run, thread_sensitive=True)
        return await ask(request, thread_id, run_id)

    async def throttled(self, request: HttpRequest) -> HttpResponseBase | None:
        """Apply the ``throttle`` hook, or ``None`` when the run may proceed."""
        if self._throttle is None:
            return None
        retry_after = await sync_to_async(self._throttle.consume, thread_sensitive=True)(request)
        if retry_after is None:
            return None
        response = JsonResponse({"error": "rate limited", "retry_after": retry_after}, status=429)
        response["Retry-After"] = str(retry_after)
        return response

    @property
    def admit_headless(self) -> Callable[[HttpRequest], Awaitable[None]] | None:
        """Counts a headless start or raises ``HeadlessThrottledError``; ``None`` with no limit."""
        throttle = self._headless_throttle
        if throttle is None:
            return None
        consume = sync_to_async(throttle.consume, thread_sensitive=True)

        async def admit(request: HttpRequest) -> None:
            retry_after = await consume(request)
            if retry_after is not None:
                raise HeadlessThrottledError(retry_after)

        return admit

    async def _authorize(self, request: HttpRequest) -> int | None:
        """Establish the user (via ``get_user``) and apply the auth gates."""
        return await aauthorize(
            request,
            get_user=self._get_user,
            require_authenticated=self._require_authenticated,
            authorize=self._authorize_predicate,
        )

    @staticmethod
    def _warn_if_not_asgi(request: HttpRequest) -> None:
        """Warn once when served over WSGI — SSE can't stream there."""
        if not isinstance(request, ASGIRequest):
            warnings.warn(
                "django-ag-ui: the AG-UI endpoint streams Server-Sent Events, which "
                "require ASGI, but this request is served over WSGI — the response "
                "will buffer instead of streaming. Deploy under an ASGI server "
                "(Daphne / Uvicorn).",
                RuntimeWarning,
                stacklevel=2,
            )

    def _require_a_model(self) -> None:
        """Refuse an endpoint with no model, here rather than one request later."""
        if self._agent_factory is not None or self._model_for_request is not None:
            return
        self._resolve_model()

    def _resolve_model(self) -> Any:
        model = self._model if self._model is not None else self._config.model
        if model is None:
            raise ImproperlyConfigured(
                "django-ag-ui requires a model: set DJANGO_AG_UI['MODEL'] "
                "(e.g. 'anthropic:claude-sonnet-5-6') or pass model= to "
                "AGUIServer / DjangoAGUIView.",
            )
        return self._resolve_model_value(model)

    def _resolve_model_value(self, model: Any) -> Any:
        """Apply the credential path to a model value, whatever supplied it."""
        if isinstance(model, str) and (
            self._config.api_key is not None or self._provider is not None
        ):
            return build_model(model, api_key=self._config.api_key, provider=self._provider)
        return model

    def _resolve_instructions(self) -> str:
        if self._instructions is not None:
            return self._instructions
        return self._config.system_prompt or DEFAULT_SYSTEM_PROMPT

    def _resolve_audit_logger(self) -> AuditLogger:
        return self._audit_logger if self._audit_logger is not None else NullAuditLogger()


@dataclass(frozen=True)
class _Ready:
    run_input: Any
    options: dict[str, Any]
    preserve_file_data: bool

    @property
    def refusal(self) -> str | None:
        options = self.options
        history, source = options["message_history"], options["source_messages"]
        run = options["goes_on_from"]
        posted = with_server_files(self.run_input.messages, source or [])
        source = source and [m for m in source if run is None or m.id not in run.asked]
        files = self.preserve_file_data
        return compacted_away_turn(history, source, posted, preserve_file_data=files)


@dataclass(frozen=True)
class _Asked:
    """The run that asked for approval, its calls a request answers, and if the thread waits."""

    by: str
    calls: frozenset[str]
    parked: bool = False


def _answers_what_it_cuts(ready: _Ready) -> list[str]:
    """The calls a resume answers that go with the answer to a prompt it sends again."""
    history = ready.options["message_history"]
    answered = _resumed_calls(ready.run_input)
    if history is None or not answered:
        return []
    files = ready.preserve_file_data
    kept, turn = continued_history(history, ready.run_input.messages, preserve_file_data=files)
    again = asked_again(None, turn)
    if again in {prompt.id for prompt in thread_prompts_of(history) or ()}:
        kept = with_prompts_ahead(history, again, stored=True) or []
    return sorted(answered & (_pending(history) - _pending(kept)))


def _in_a_child(stored: Conversation | None) -> bool:
    """No row: `..._the_tools_only_with_the_setting`; parent: `..._in_a_childs_thread_...`."""
    return stored is not None and (stored.parent is not None or bool(_chain(stored)))


def _chain(stored: Conversation | None) -> list[list[str]]:
    """Whom the thread's runs act as, ``[]`` for the person alone."""
    return [] if stored is None or stored.lineage is None else stored.lineage.chain


async def _written(model: Any, *where: Q, **fields: Any) -> bool:
    """Read where the rows are written: a replica behind would miss one just queued."""
    if model is None:
        return False
    rows = model._default_manager.using(router.db_for_write(model))
    return await rows.filter(*where, **fields).aexists()


def _unlinked(stored: Conversation | None) -> bool:
    return stored is None or stored.lineage is None


def _beside_client_tools(
    routines: FunctionToolset[Any] | None, client_tools: Collection[str]
) -> list[Any]:
    """The routine tools less any name the page posted a tool under, which would fail the run."""
    if routines is None:
        return []
    return [routines.filtered(lambda ctx, tool_def: tool_def.name not in client_tools)]


def _lacks_answers(posted: Sequence[Message], stored: Sequence[Message]) -> bool:
    """Whether ``posted`` is only a new turn, as it leaves out what ``stored`` answers in it."""
    if not all(isinstance(m, UserMessage | ToolMessage) for m in posted):
        return False
    prompts, asked = {m.id for m in posted}, None
    for message in stored:
        asked = message.id if isinstance(message, UserMessage) else asked
        if isinstance(message, AssistantMessage) and asked in prompts:
            return True
    return False


def _after_cleaned_file(posted: list[Message]) -> list[Message]:
    """What ``posted`` adds after its last cleaned file, an answer the adapter cannot see."""
    kinds = [getattr(message, "activity_type", None) for message in reversed(posted)]
    if STRIPPED_FILE_ACTIVITY_TYPE not in kinds:
        return posted
    return posted[len(posted) - kinds.index(STRIPPED_FILE_ACTIVITY_TYPE) :]


def _row(stored: Conversation) -> list[Message]:
    """The messages of the ``stored`` thread, without the record of the run that saved them."""
    return split_saved_run(read_row(stored))[0]


def _stored_offered(stored: Conversation | None) -> list[str]:
    try:
        messages = [] if stored is None else read_row(stored)
    except ValidationError:
        return []
    return split_guides_offered(messages)[1]


def _log_selection(run_input: Any, selection: Any) -> None:
    if not _logger.isEnabledFor(logging.DEBUG):
        return
    _logger.debug(
        "guides for run %s: loaded=%s catalog=%s withheld=%s",
        run_input.run_id,
        [guide.name for guide in selection.loaded],
        [guide.name for guide in selection.catalog],
        [f"{w.guide.name}:{w.reason}" for w in selection.withheld],
    )


def _parsed_run_input(body: bytes) -> RunAgentInput:
    """The run a body asks for, as `_with_lists` leaves it."""
    return _with_lists(AGUIAdapter.build_run_input(body))


def _with_lists(run_input: RunAgentInput) -> RunAgentInput:
    """``tools`` and ``context`` as lists: AG-UI lets both be ``None``."""
    lists = {"tools": run_input.tools or [], "context": run_input.context or []}
    return run_input.model_copy(update=lists)


def _unprefixed(run_input: Any) -> HttpResponseBase | None:
    """A ``400`` for answers Pydantic AI would fail the run on, once its claim used up the park."""
    sent = [entry.interrupt_id for entry in run_input.resume or ()]
    ids = [interrupt_id for interrupt_id in sent if not interrupt_id.startswith("int-")]
    if not ids:
        return None
    body = {"error": "an interruptId in resume does not start with 'int-'", "interrupt_ids": ids}
    return JsonResponse({**body, "thread_id": run_input.thread_id}, status=400)


async def _closed(
    denied: set[str], run_input: Any, history: list[Any] | None, state: Any, steps: Any
) -> set[str]:
    """The ``denied`` calls that a record shows are not open; none where no record can tell."""
    if history is not None:
        return denied - _pending(history)
    if state is not None and state.status is ThreadRunStatus.WAITING:
        browser = {tool.name for tool in run_input.tools}
        asked = {c.tool_call_id for c in open_calls(run_input) if c.tool_name in browser}
        return denied - asked - {call.tool_call_id for call in state.waiting}
    runs = await steps.list_runs(conversation_id=run_input.thread_id)
    if not runs:
        return set()
    snapshot = await steps.latest_snapshot(run_id=runs[-1].run_id, include_interrupted=True)
    messages = [] if snapshot is None else snapshot.messages
    parts = [part for message in messages for part in message.parts]
    told = {
        p.tool_call_id for p in parts if isinstance(p, ToolReturnPart) and p.outcome != "denied"
    }
    return denied & told - _pending(messages)


async def _logged_as_run(denied: set[str], runs: Any, state: Any, request: HttpRequest) -> set[str]:
    """The ``denied`` calls that ran, by the newest log to name each, back from the last run's."""
    ran, unseen, read = set[str](), set(denied), set[str]()
    at = None if state is None else state.last_run_id
    while unseen and at is not None and at not in read:
        read.add(at)
        events = [entry.event for entry in await runs.read(at, request=request)]
        started = logged_start(events)
        if started is None or started.thread_id != state.thread_id:
            break
        last = {event["toolCallId"]: event for event in events if event["type"] in _CALL_EVENTS}
        ran |= {call for call in unseen & last.keys() if _ran(last[call])}
        unseen -= last.keys()
        at = started.parent_run_id
    return ran


def _ran(event: dict[str, Any]) -> bool:
    return event["type"] == "TOOL_CALL_RESULT" and event.get(OUTCOME_FIELD) not in _NOT_RUN


def _pending(messages: Sequence[ModelMessage]) -> set[str]:
    return {call.tool_call_id for call in pending_tool_calls(messages)}


def _asked_in(history: Sequence[ModelMessage]) -> set[str]:
    """The calls the last response of ``history`` is marked as waiting on."""
    last = next((m for m in reversed(history) if isinstance(m, ModelResponse)), None)
    return set() if last is None else {*(last.metadata or {}).get(WAITING_MARK, ())}


def _naming(run_input: Any, answers_run: str | None) -> Any:
    """``run_input`` naming the run it answers, whose log holds a call its tool asks about again."""
    if answers_run is None:
        return run_input
    return run_input.model_copy(update={"parent_run_id": answers_run})


def _answering(run_input: Any, answers_run: str | None) -> dict[str, Any]:
    """The answers a worker runs in place of the posted ones, and the run they answer."""
    if answers_run is None:
        return {}
    entries = [entry.model_dump(mode="json", by_alias=True) for entry in run_input.resume or ()]
    return {"resume": entries, "parentRunId": answers_run}


def _resumed_calls(run_input: Any) -> set[str]:
    return {entry.interrupt_id.removeprefix("int-") for entry in run_input.resume or ()}


def _answers_past_request(
    run_input: Any, history: Sequence[ModelMessage], run_id: str, *, files: bool
) -> bool:
    """Whether a new answer is for a call past ``history``; old results posted again are none."""
    replies = [message for message in history if isinstance(message, ModelResponse)]
    if replies and replies[-1].run_id == run_id:
        return False
    called = {call.tool_call_id for reply in replies for call in reply.tool_calls}
    posted = without_subagent_messages(run_input).messages
    _, turn = continued_history(history, posted, preserve_file_data=files)
    told = {message.tool_call_id for message in turn if isinstance(message, ToolMessage)}
    return not _resumed_calls(run_input) | told <= called


def _unheld(thread_id: str, calls: Collection[str]) -> HttpResponseBase:
    body = {"error": "no call is held for that answer", "calls": sorted(calls)}
    return JsonResponse({**body, "thread_id": thread_id}, status=404)


def _reused(run_id: str) -> HttpResponseBase:
    return JsonResponse({"error": "that run id was used before", "run_id": run_id}, status=409)


def _busy(thread_id: str, run_id: str | None) -> HttpResponseBase:
    body = {"error": "the thread has a run in progress", "thread_id": thread_id, "run_id": run_id}
    return JsonResponse(body, status=409)


def _not_parked(thread_id: str, error: RunNotParkedError) -> HttpResponseBase:
    if error.active_run_id is not None:
        return _busy(thread_id, error.active_run_id)
    return JsonResponse({"error": "no resumable run", "run_id": error.run_id}, status=404)


def _marked_by_server(run_input: Any, stored: Conversation | None) -> Any:
    """``run_input`` with a client's claims of the server's marks dropped, the stored ones lent."""
    row = [] if stored is None else _row(stored)
    messages = [without_answered_by(message) for message in run_input.messages]
    messages = lend_named_by_server(lend_answered_by(messages, row), row)
    messages = lend_sent_by_tool(messages, row)
    return run_input.model_copy(update={"messages": messages})


__all__ = ["DjangoAGUIView"]
