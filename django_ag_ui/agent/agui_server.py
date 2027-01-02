from __future__ import annotations

import copy
import dataclasses
import math
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from datetime import timedelta
from io import BytesIO
from typing import Any, cast

from ag_ui.core import (
    AgentCapabilities,
    ExecutionCapabilities,
    HumanInTheLoopCapabilities,
    IdentityCapabilities,
    MultiAgentCapabilities,
    MultimodalCapabilities,
    MultimodalInputCapabilities,
    ReasoningCapabilities,
    ToolsCapabilities,
    TransportCapabilities,
)
from django.core.checks import CheckMessage
from django.core.checks import Warning as CheckWarning
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.urls import URLPattern, path
from django_spec_agents import ToolGuard
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.agent.types.agent_factory_fn import AgentFactoryFn
from django_spec_agents.child_sessions.types.child_session_spend import ChildSessionSpend
from django_spec_agents.child_sessions.types.inbound_queue import InboundQueue
from django_spec_agents.child_sessions.wake_thread import wake_thread
from django_spec_agents.child_sessions.waking_inbound_queue import WakingInboundQueue
from django_spec_agents.headless.types.firing_queue import FiringQueue
from django_spec_agents.headless.types.headless_runner import HeadlessRunner
from django_spec_agents.integrations.resolve_spec_mapping import resolve_spec_mapping
from django_spec_agents.integrations.types.spec_source import SpecSource
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.persistence.null_attachment_store import NullAttachmentStore
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.persistence.types.attachment_store import AttachmentStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.persistence.types.unlinkable_conversation_store import (
    UnlinkableConversationStore,
)
from django_spec_agents.persistence.utils import owner_id_for
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize

from django_ag_ui.agent.cancel_view import CancelView
from django_ag_ui.agent.capabilities_view import CapabilitiesView
from django_ag_ui.agent.checked_pattern import CheckedPattern
from django_ag_ui.agent.claim_lapsed_error import ClaimLapsedError
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.events_view import EventsView
from django_ag_ui.agent.fork_view import ForkView
from django_ag_ui.agent.mcp_apps_view import MCPAppsView
from django_ag_ui.agent.queued_browser_start import QueuedBrowserStart
from django_ag_ui.agent.read_row import read_row
from django_ag_ui.agent.run_owner import RunOwner
from django_ag_ui.agent.runs_view import RunsView
from django_ag_ui.agent.task_controls_view import TaskControlsView
from django_ag_ui.agent.tools_view import ToolsView
from django_ag_ui.agent.types.before_chat_run import BeforeChatRun
from django_ag_ui.agent.types.spec_capability_source import SpecCapabilitySource
from django_ag_ui.agent.types.spec_toolset_source import SpecToolsetSource
from django_ag_ui.agent.types.stored_browser_input import StoredBrowserInput
from django_ag_ui.agent.types.throttle import Throttle
from django_ag_ui.agent.unstored_queue import UnstoredQueue
from django_ag_ui.agent.utils import claim_headless, give_back, kept_for_worker, queued_record
from django_ag_ui.check_no_dotted_paths import check_no_dotted_paths
from django_ag_ui.check_removed_settings import check_removed_settings
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.a2ui_catalog import A2UICatalog
from django_ag_ui.config.types.ag_ui_config import AGUIConfig
from django_ag_ui.constants import (
    A2UI_RENDER_TOOL_NAME,
    CONTRACT_VERSION,
    RUN_LEASE,
    SURFACE_ROUTES,
    THREAD_STORED,
)
from django_ag_ui.mentions.checked_mentions import checked_mentions
from django_ag_ui.mentions.mentions_view import MentionsView
from django_ag_ui.mentions.types.mention_source import MentionSource
from django_ag_ui.persistence.attachments_view import AttachmentsView
from django_ag_ui.persistence.null_transcription_backend import NullTranscriptionBackend
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.stored_for_caller import stored_for_caller
from django_ag_ui.persistence.thread_read_view import ThreadReadView
from django_ag_ui.persistence.threads_view import ThreadsView
from django_ag_ui.persistence.transcribe_view import TranscribeView
from django_ag_ui.persistence.types.child_threads import ChildThreads
from django_ag_ui.persistence.types.mount_identity import MountIdentity
from django_ag_ui.persistence.types.thread_activity_source import ThreadActivitySource
from django_ag_ui.persistence.types.transcription_backend import TranscriptionBackend
from django_ag_ui.skills.skill_registry import SkillRegistry
from django_ag_ui.skills.skills_view import SkillsView

DEFAULT_NAMESPACE = "ag_ui"
SESSION_THREADS_CHECK_ID = "django_ag_ui.W003"
# A link that another write overtook is tried again on the thread as it then is.
_LINK_TRIES = 3


class AGUIServer:
    """One config object that mounts an AG-UI endpoint and its sub-views.

    The Django-idiomatic front door for the package — the ``admin.site`` idiom
    and the mirror of django-spec-mcp's ``MCPServer``. Construct it once with the tool
    registry (plus optional stores / auth), then mount its **namespaced**
    [`urls`][django_ag_ui.AGUIServer.urls] with ``path()``:

        from django_ag_ui import AGUIServer

        agent = AGUIServer(registry, csrf_exempt=False)

        urlpatterns = [
            path("agent/", agent.urls),
        ]
        # reverse("ag_ui:endpoint") · "ag_ui:tools" · "ag_ui:threads" · ...

    The registry is passed **once**: the object builds the agent view
    ([`DjangoAGUIView`][django_ag_ui.DjangoAGUIView]) *and* the read-only
    tool catalog ([`ToolsView`][django_ag_ui.ToolsView]) from it. The
    mount point is the consumer's to choose the Django way, so there is no
    ``prefix=``.

    **What gets mounted.** The agent endpoint (``endpoint``), its tool catalog
    (``tools``), the MCP Apps views relay (``mcp_apps``, ``mcp-apps/``) and the capabilities
    document (``capabilities``, ``capabilities/``) always mount.
    The rest mount only when their backend is *active*:

    - ``skills`` — a [`SkillRegistry`][django_ag_ui.SkillRegistry] or a
      ``skill_policy`` was passed (``skills/``, GET JSON for ``data-skills-url``).
    - ``skill_editor`` / ``skill_editor_item`` — ``skill_editor=True``
      (``skills/editor/`` + ``skills/editor/<id>/``, see
      [`SkillEditorView`][django_ag_ui.skills.skill_editor_view.SkillEditorView]).
    - ``routines`` / ``routine`` / ``routine_run`` / ``routine_runs`` — a
      ``routine_model`` was passed (``routines/``, ``routines/<id>/``, ``.../run/`` and
      ``.../runs/``, see
      [`RoutineEditorView`][django_ag_ui.routines.routine_editor_view.RoutineEditorView]).
    - ``connectors_available`` / ``connector_authorize`` / ``connector_callback`` —
      ``connectors=`` was passed (``connectors/available/``, ``connectors/<id>/authorize/``
      and ``.../callback/``); with ``connector_editor=True``
      also ``connectors`` / ``connector`` / ``connector_test`` (``connectors/``,
      ``connectors/<id>/`` and ``.../test/``, see
      [`ConnectorEditorView`][django_ag_ui.connectors.ConnectorEditorView]).
    - ``widgets`` / ``widget`` / ``widget_refresh`` / ``widget_actions`` / ``widget_pin`` —
      ``widgets=`` was passed (``widgets/``, ``widgets/<id>/``, ``.../refresh/``,
      ``.../actions/`` and ``.../pin/``, see
      [`WidgetsView`][django_ag_ui.widgets.WidgetsView]).
    - ``mentions`` — ``mentions=`` names a source (``mentions/``, the composer's
      ``data-mentions-url``, see [`MentionsView`][django_ag_ui.mentions.MentionsView]).
    - ``named_agents`` — ``named_agents=`` was passed (``named-agents/``); with
      ``named_agent_editor=True`` also ``named_agent`` (``named-agents/<id>/``, see
      [Named agents](named-agents.md)).
    - ``threads`` / ``thread`` — the conversation store is not a
      ``NullConversationStore`` (``threads/`` + ``threads/<id>/``, the history
      drawer's ``data-threads-url``). A ``thread_activity_source=`` puts pushed
      activities back into what that route serves, and into what
      ``threads/<id>/events/`` opens with for a client that rejoins a run; without
      one, a restored thread is the model's message history and nothing else,
      which is where a pushed chart is missing from. See
      [`ThreadActivitySource`][django_ag_ui.ThreadActivitySource]. A
      ``DjangoSessionConversationStore`` never keeps a run's thread, so a system check,
      ``django_ag_ui.W003``, warns of a mount on one, also under a
      ``ScopedConversationStore``.
    - ``attachments`` / ``attachment`` — the attachment store is not a
      ``NullAttachmentStore`` (``attachments/`` + ``attachments/<id>/``, the
      composer's ``data-attachments-url``).
    - ``transcribe`` — the transcription backend is not a
      ``NullTranscriptionBackend`` (the mic's ``data-transcribe-url``).
    - ``resume`` / ``fork`` / ``runs`` — a ``step_store`` is configured.
    - ``thread_events`` / ``thread_cancel`` — a ``run_store`` is configured
      (``threads/<id>/events/``, a run's log replayed and tailed, and
      ``threads/<id>/cancel/``; see [Detached runs](detached-runs.md)).
    - ``thread_tasks`` / ``thread_task_steer`` / ``thread_task_answer`` /
      ``thread_task_cancel`` — a ``run_store`` is configured (``threads/<id>/tasks/``
      and ``threads/<id>/tasks/<task_id>/steer|answer|cancel/``, a live run's sub-agent
      tasks; see [Task controls](subagents.md#task-controls)).
    - ``thread_delegation_stop`` — a ``run_store`` is configured
      (``threads/<id>/delegations/<delegation_id>/stop/``, any running delegation; see
      [Stopping a delegation](subagents.md#stopping-a-delegation)).
    - ``thread_read`` — a ``run_store`` and a live conversation store
      (``threads/<id>/read/``, ``POST`` marks the thread read); with a run
      store the ``threads/`` rows also carry each thread's run status, see
      [Thread status](detached-runs.md#thread-status).
    - ``thread_children`` — ``child_threads=`` was passed, a callable returning the
      [`AGUIHeadlessRunner`][django_ag_ui.agent.headless_runner.AGUIHeadlessRunner]
      that holds every mount (``threads/<id>/children/``; ``DELETE threads/<id>/`` then
      keeps the thread's children, see
      [Delete a parent](detached-runs.md#delete-a-parent)).

    Collaborators are **passed here or absent**: there is no settings fallback,
    and the keys that once held a dotted path are refused at startup by
    ``check_removed_settings`` rather
    than ignored. Unpassed, each falls back to its ``Null*`` backend, so a bare
    ``AGUIServer(registry)`` serves the agent endpoint and its tool catalog and
    nothing else.

    A collaborator handed a **dotted path** is refused here too
    (``check_no_dotted_paths``): there is no ``import_string`` to resolve it, and
    a string otherwise constructs, mounts that collaborator's endpoints, and fails
    on the first request instead.

    **Request policy, closed by default.** ``require_authenticated`` /
    ``get_user`` / ``authorize`` / ``csrf_exempt`` are forwarded to **every**
    view this object builds, so one policy governs the whole mount — including
    the write endpoints (attachment upload / delete, thread rename / delete,
    transcribe), which ``csrf_exempt=True`` exempts alongside the run endpoint. The
    skill, routine, connector, widget and named agent views treat an unstated
    ``csrf_exempt`` as ``False``; see [User skills](user-skills.md) and
    [Routines](routines.md).
    ``require_authenticated`` defaults to **True**, so a bare
    ``AGUIServer(registry)`` serves nobody who is not logged in; pass
    ``require_authenticated=False`` to serve anonymous runs deliberately. The
    agent view's ``model`` and ``instructions`` fall back to the
    ``DJANGO_AG_UI`` settings when not passed.

    **Anonymous scoping caveat.** With ``require_authenticated=False`` and a
    model-backed store, an anonymous request has no owner id. The reference
    contrib stores refuse anonymous thread / attachment operations unless built
    with ``allow_anonymous=True`` (which buckets per browser session), so leave
    the default in place — or pass a ``get_user`` hook — whenever the store
    persists, rather than relying on owner scoping to isolate anonymous visitors
    from one another.

    **Spec tools.** ``service_specs`` takes a ``name -> spec`` mapping of
    django-service-specs specs, a spec registry (the kernel's ``SpecRegistry``,
    the single declaration site for a project exposing the same specs over
    several transports), or an already-built ``SpecToolset`` /
    ``SpecCapability``:

        AGUIServer(registry, service_specs=spec_registry.by_tag("public"))
        AGUIServer(registry, service_specs=SpecToolset(SPECS, max_page_size=50))

    A spec declares what a caller with no HTTP request has to be told -- its
    ``reads`` and ``shapes`` -- on itself, so a registry and its ``specs()``
    serve the same tools. A registry is still handed to the toolset as given,
    never rebuilt from its flattened mapping.

    A filtered registry view (``by_tag`` / ``subset``) is itself a registry, so
    two endpoints can be given different projections with no shared state. The
    pre-built form is the only way to reach a toolset knob (``max_page_size``, an
    ``exception_map``, ``pool_seeds``, a ``call_seeds`` override,
    ``require_permissions=False`` while migrating) without abandoning
    ``service_specs=`` for ``capabilities=``,
    which the tool catalog never sees; it is attached as itself and its ``specs``
    are read for the catalog, so the powerful form keeps the tool-call card
    labels. The parameter's union covers all four shapes, the last two matched
    structurally because ``django_spec_agents.spec_tools``' own types cannot be
    named from a package that only optionally installs what they import. Requires
    the ``django-ag-ui[specs]`` extra.

    A tool's description is its ``descriptions=`` entry on a pre-built toolset; an
    undescribed spec warns and reaches the model with none. ``spec_docstring_descriptions=True``
    makes the spec's docstring the fallback for a mapping or registry source; a pre-built
    toolset carries its own ``docstring_descriptions``, so combining the two raises
    ``ImproperlyConfigured``.

    **MCP tools.** ``mcp_server`` takes a django-spec-mcp ``MCPServer`` and
    bridges its tools into the agent in process, through django-spec-agents'
    ``MCPToolset``: the advertised schemas, argument validation and permissions
    are the HTTP transport's own, acting as the request's user, with no network
    hop. Its tools are listed in the tool catalog after the registry's, and a
    registry tool wins a name both define. Requires the ``django-ag-ui[mcp]``
    extra.

        AGUIServer(registry, mcp_server=mcp_server)

    **One agent, many runs.** The endpoint builds its agent once and reuses it
    rather than re-deriving every tool's JSON Schema per request.
    ``model_for_request(request)`` and ``instructions_for_request(request)`` are
    the two hooks that vary it — the per-tenant model and the per-tenant system
    prompt — and they ride the *run*, through pydantic-ai's own per-run
    ``model`` / ``instructions``:

        AGUIServer(registry, model_for_request=lambda r: r.tenant.model)

    **Rate limiting.** ``throttle`` takes a
    ``Throttle`` — one ``consume(request)``
    returning the suggested ``Retry-After`` in seconds, or ``None`` to allow the
    run — and applies to the **agent endpoint only**, the one that costs a model
    call per request. It runs after authentication, so a limiter can key on the
    acting user rather than only an IP:

        AGUIServer(registry, throttle=FixedWindowThrottle(max_runs=20, per_seconds=60))

    ``transcribe_throttle`` is the same seam on ``transcribe/``, the other route
    that spends provider money per request — authentication bounds *who* may call
    it, not how often. It is a **separate** argument rather than a second use of
    ``throttle`` because one limiter instance is one counter: sharing would let
    voice clips eat the run budget, and the two want different numbers anyway.
    ``mcp_apps_throttle`` is the same again on ``mcp-apps/``, whose ``tools/call`` runs a
    service for each request a view sends, and ``mentions_throttle`` on the searches of
    ``mentions/``, which a composer sends while the person types.

        AGUIServer(
            registry,
            throttle=FixedWindowThrottle(max_runs=20, per_seconds=60),
            transcribe_throttle=FixedWindowThrottle(
                max_runs=60, per_seconds=60, namespace="transcribe"
            ),
        )

    ``headless_throttle`` counts the runs nobody posted, a wake included, and refuses one with
    [`HeadlessThrottledError`][django_ag_ui.agent.headless_throttled_error.HeadlessThrottledError].
    ``before_run(request, thread_id, run_id)`` may refuse a run a browser posted by returning a
    response, after ``throttle`` and the other checks and before the run claims its thread. See
    [`before_run=`](configuration.md#before_run).

    **Per-run dependencies.** ``deps_factory`` is a ``request -> AgentDeps``
    callable replacing the default, which binds the acting user, their IP, and
    the run's request under ``call_context["request"]``. Use it to carry
    project-specific per-run context on an ``AgentDeps`` subclass, or to seed
    ``AgentDeps.state`` with a Pydantic model — the only way to have AG-UI's
    inbound shared state *validated*, since pydantic-ai validates it against
    ``type(deps.state)``. Whatever it returns reaches every tool, toolset and
    capability as ``ctx.deps``. A factory replaces the default whole, so one
    serving spec tools whose callables or permission checks read ``request``
    puts the request in ``call_context`` itself. On a headless run the request is
    ``headless_request``: its ``body`` is ``b""``, so a factory that parses it as JSON
    checks for an empty body first.

    **Durable step persistence.** ``step_store`` is a *factory* — a
    ``request -> StepStore`` callable rather than a shared store, because the
    ``pydantic-ai-harness`` step-store protocol carries no request. When set,
    every run attaches a ``StepPersistence`` capability recording an owner-scoped
    run / event / snapshot / tool-effect ledger, and three owner-scoped endpoints
    mount: ``resume/<run_id>/`` and ``fork/<run_id>/`` seed a new run with a prior
    run's last continuable snapshot, and ``runs/`` indexes the user's runs so a
    client can *discover* what it may resume rather than only continuing a run
    whose id it still holds. A fork opens a new thread: posted to one the caller
    already has stored, the run's own included, it answers ``409``. Pass
    ``DefaultStepStore``
    (its constructor *is* the factory) for the reference model-backed store, or
    any such callable. Requires the ``django-ag-ui[harness]`` extra.

    The ledger is scoped by **owner**, not by endpoint, so two mounts handed the
    same factory share one user's run list: a run recorded at ``/internal/agent``
    is listed at ``/public/agent/runs/`` and can be resumed there, under the
    public agent's model, tools and guard policy. Wrap the factory in a
    [`ScopedStepStore`][django_ag_ui.ScopedStepStore] to keep them apart, exactly
    as ``ScopedConversationStore`` does for thread history.

    **Detached and headless runs.** ``run_store`` takes a django-spec-agents
    ``RunStore``. With one, an authenticated run claims its thread (a second start gets a
    409 naming the run), logs its events, and may ask to outlive its client with
    ``forwardedProps.detach``. ``id`` keys the mount for an
    [`AGUIHeadlessRunner`][django_ag_ui.agent.headless_runner.AGUIHeadlessRunner], which
    starts runs as ``headless_request(principal)``. Without a run store nothing changes.
    See [Detached and headless runs](detached-runs.md). ``firing_queue`` queues a detached
    browser run for a worker; see [Queued runs](queued-runs.md#a-detached-browser-start).
    ``name`` and ``description`` say who the mount is: when any of them or ``id`` is set,
    ``threads/`` serves the three as its ``agent`` object.

    **User skills.** ``skill_policy`` takes a django-spec-agents ``SkillPolicy``:
    the ``skills/`` catalog lists each caller's stored skills beside the
    registry's, and every run gets the caller's model-invocable ones through
    ``StoredSkills``, with its authoring tools when ``skill_authoring=True``. Those
    tools send the ``ag_ui.skills_changed`` CUSTOM event after each write.
    The policy is wrapped so the registry's skill names are reserved. An
    ``agent_factory`` builds its own agent and gets none of this. See
    [User skills](user-skills.md).

    **Guides.** ``guides`` takes django-spec-agents ``Guide``s: every run offers those whose
    routes match the ``route_id`` of the request's ``place`` context entry and whose tools the
    run has, by exact name, and loads the route-matched auto-load ones into its instructions,
    after the operator text, within ``guide_budget`` characters. ``check_guides()`` returns
    the Django check errors for a guide naming a tool the mount cannot offer, counting
    ``guide_client_tools`` as offered. A guide's name is reserved against stored skills.
    ``guide_visible(request, guide)`` returning false withholds a guide from that caller; it
    is called once per run, off the event loop, so it may read the database. A guide the
    thread loaded through ``load_capability`` stays offered on a later route. See
    [Guides](guides.md).

    **Routines.** ``routine_model`` takes a django-spec-agents ``AbstractRoutine``
    subclass: the ``routines/`` editor serves the caller's routines on this mount's ``id``.
    A firing of one with an ``actor`` runs as that named agent, looked up in the model's
    ``named_agent_model()``, and needs ``inbound_queue=``. A run that saves a routine sends
    ``ag_ui.invalidate`` with the ``routines`` key.
    ``routine_authoring=True`` offers the runs a person starts django-spec-agents' tools
    that list, create, change and pause the caller's routines, each write waiting for the
    person's approval. A headless run and a child session's thread are never offered them.
    The ``tools/`` catalog lists them.
    ``routine_card_text(card)`` words that approval: it gets a django-spec-agents
    ``RoutineCard`` and returns the text the person reads. It needs ``routine_authoring=True``.
    See [Routines](routines.md).

    **Connectors.** ``connectors`` takes a
    [`ConnectorMount`][django_ag_ui.connectors.ConnectorMount]: every run gets the caller's
    enabled connectors' approved tools after the MCP bridge, each call asking the user
    unless it is always allowed and the policy's ``can_always_allow_tool``, or
    ``can_always_allow`` where it has none, admits it, and each call's ``TOOL_CALL_START``
    and approval name the connector. ``connector_editor=True`` mounts the editor,
    CSRF-checked unless ``csrf_exempt=True``. See [Connectors](connectors.md).

    **Saved widgets.** ``widgets`` takes a [`WidgetMount`][django_ag_ui.widgets.WidgetMount]:
    ``widgets/`` saves the surfaces the agent drew, then lists, refreshes and pins them for
    each viewer, shares them or takes them back, and takes their buttons' clicks, with no model
    in the loop. It needs ``step_store=``. See [Saved widgets](widgets.md).

    **A2UI.** ``a2ui_catalog`` is the catalog the pages register, or a callable taking the
    request, for the headless runs of a mount with ``A2UI`` enabled: a routine or a child
    session has no page to post one. It wins over the ``a2ui_catalog`` of ``config``. See
    [Surfaces in headless runs](a2ui.md#surfaces-in-headless-runs).

    **Mentions.** ``mentions`` takes [`MentionSource`][django_ag_ui.MentionSource]s: each
    says what one trigger character finds in the composer, served at ``mentions/``, and what
    the agent is told of what a person picked. A run resolves every reference again as its own
    user, inside the fenced client context. See [Mentions](mentions.md).

    **Named agents.** ``work_items`` takes your django-spec-agents ``AbstractWorkItem``
    subclass: a thread whose stored lineage has a chain runs as that chain, its links looked up
    again on every run, and a work item's thread with no stored lineage is refused. It needs
    ``id=`` and ``inbound_queue=``. See
    [Work a named agent does](detached-runs.md#work-a-named-agent-does).
    ``named_agents`` takes your ``AbstractNamedAgent`` subclass: ``named-agents/`` lists the
    agents whose ``agent_id`` is this mount's ``id``, and ``named_agent_editor=True`` lets
    people create and edit them. It needs ``id=``, and the model that ``work_items`` and
    ``routine_model`` name in ``named_agent_model()``. See [Named agents](named-agents.md).

    **Namespacing.** [`urls`][django_ag_ui.AGUIServer.urls] returns the
    ``(patterns, app_name, namespace)``
    triple ``path()`` mounts directly (like ``admin.site.urls`` — no
    ``include()``), so endpoint names are namespaced (``namespace``, default
    ``"ag_ui"``) and multiple mounts don't collide — ``reverse("ag_ui:endpoint")``.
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
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        skills: SkillRegistry | None = None,
        skill_policy: Any = None,
        skill_editor: bool = False,
        skill_authoring: bool = False,
        conversation_store: ConversationStore | None = None,
        thread_activity_source: ThreadActivitySource | None = None,
        step_store: Callable[[HttpRequest], Any] | None = None,
        deps_factory: Callable[[HttpRequest], AgentDeps] | None = None,
        throttle: Throttle | None = None,
        headless_throttle: Throttle | None = None,
        before_run: BeforeChatRun | None = None,
        transcribe_throttle: Throttle | None = None,
        mcp_apps_throttle: Throttle | None = None,
        attachment_store: AttachmentStore | None = None,
        transcription_backend: TranscriptionBackend | None = None,
        toolsets: list[Any] | None = None,
        capabilities: list[Any] | None = None,
        agent_factory: AgentFactoryFn | None = None,
        mcp_server: Any = None,
        service_specs: Mapping[str, Any]
        | SpecSource
        | SpecToolsetSource
        | SpecCapabilitySource
        | None = None,
        spec_docstring_descriptions: bool = False,
        provider: Any = None,
        config: AGUIConfig | None = None,
        namespace: str = DEFAULT_NAMESPACE,
        run_store: RunStore | None = None,
        id: str | None = None,
        name: str | None = None,
        description: str | None = None,
        inbound_queue: InboundQueue | None = None,
        child_spend: ChildSessionSpend | None = None,
        firing_queue: FiringQueue | None = None,
        routine_model: Any = None,
        routine_authoring: bool = False,
        routine_card_text: Callable[[Any], str] | None = None,
        child_threads: Callable[[], ChildThreads] | None = None,
        connectors: Any = None,
        connector_editor: bool = False,
        widgets: Any = None,
        mentions: Sequence[MentionSource] = (),
        mentions_throttle: Throttle | None = None,
        work_items: Any = None,
        named_agents: Any = None,
        named_agent_editor: bool = False,
        guides: Sequence[Any] = (),
        guide_budget: int | None = None,
        guide_client_tools: Collection[str] = (),
        guide_visible: Callable[[HttpRequest, Any], bool] | None = None,
        a2ui_catalog: A2UICatalog | None = None,
    ) -> None:
        check_removed_settings()
        # The same mistake in its constructor-shaped form: a name where an object belongs.
        check_no_dotted_paths(
            a2ui_catalog=a2ui_catalog,
            agent_factory=agent_factory,
            attachment_store=attachment_store,
            audit_logger=audit_logger,
            authorize=authorize,
            capabilities=capabilities,
            conversation_store=conversation_store,
            deps_factory=deps_factory,
            get_user=get_user,
            mcp_server=mcp_server,
            instructions_for_request=instructions_for_request,
            model_for_request=model_for_request,
            provider=provider,
            run_store=run_store,
            inbound_queue=inbound_queue,
            child_spend=child_spend,
            connectors=connectors,
            widgets=widgets,
            firing_queue=firing_queue,
            routine_model=routine_model,
            routine_card_text=routine_card_text,
            service_specs=service_specs,
            skills=skills,
            skill_policy=skill_policy,
            step_store=step_store,
            thread_activity_source=thread_activity_source,
            throttle=throttle,
            toolsets=toolsets,
            transcribe_throttle=transcribe_throttle,
            mcp_apps_throttle=mcp_apps_throttle,
            mentions=mentions,
            mentions_throttle=mentions_throttle,
            transcription_backend=transcription_backend,
            work_items=work_items,
            named_agents=named_agents,
        )
        self._registry = registry
        self.id = id
        self.name = name
        self.description = description
        if inbound_queue is not None and id is None:
            raise ImproperlyConfigured(
                "AGUIServer(inbound_queue=) needs id=: a child's report names its agent"
            )
        if child_threads is not None and id is None:
            raise ImproperlyConfigured(
                "AGUIServer(child_threads=) needs id=: a child names its parent by its mount"
            )
        if work_items is not None and inbound_queue is None:
            raise ImproperlyConfigured(
                "AGUIServer(work_items=) needs inbound_queue= and id=: a named agent's work "
                "reports to the thread that asked for it"
            )
        self._child_threads = child_threads
        self._inbound_queue = inbound_queue
        self._agent_factory = agent_factory
        self._run_store = run_store
        self._skills = skills
        self._namespace = namespace
        self._config: AGUIConfig = _with_registry_prompts(
            config if config is not None else build_ag_ui_config(), registry
        )
        if a2ui_catalog is not None:
            self._config = dataclasses.replace(self._config, a2ui_catalog=a2ui_catalog)
        self._mentions = checked_mentions(mentions, run_context=self._config.run_context)
        self._mentions_throttle = mentions_throttle
        self._policy: dict[str, Any] = {
            "require_authenticated": require_authenticated,
            "get_user": get_user,
            "authorize": authorize,
            "csrf_exempt": csrf_exempt,
        }
        self._guides = _checked_guides(guides, skills)
        self._guide_budget = guide_budget
        self._guide_client_tools = frozenset(guide_client_tools)
        self._skill_policy: Any = None
        self._skill_editor: Any = None
        if skill_policy is not None:
            capabilities = self._mount_skill_policy(
                skill_policy, capabilities, editor=skill_editor, authoring=skill_authoring
            )
        elif skill_editor or skill_authoring:
            raise ImproperlyConfigured(
                "AGUIServer(skill_editor=, skill_authoring=) need skill_policy="
            )
        if connector_editor and connectors is None:
            raise ImproperlyConfigured("AGUIServer(connector_editor=True) needs connectors=")
        self._connectors = connectors
        self._connector_editor = connector_editor
        self._conversation_store: ConversationStore = (
            conversation_store if conversation_store is not None else NullConversationStore()
        )
        self._thread_activity_source = thread_activity_source
        self._attachment_store: AttachmentStore = (
            attachment_store if attachment_store is not None else NullAttachmentStore()
        )
        self._transcription_backend: TranscriptionBackend = (
            transcription_backend
            if transcription_backend is not None
            else NullTranscriptionBackend()
        )
        self._mcp_server = mcp_server
        self._transcribe_throttle = transcribe_throttle
        self._mcp_apps_throttle = mcp_apps_throttle
        self._service_specs, self._spec_capability, self._spec_source = _resolve_spec_source(
            service_specs
        )
        if spec_docstring_descriptions and self._spec_capability is not None:
            raise ImproperlyConfigured(
                "AGUIServer(spec_docstring_descriptions=True) cannot be combined with a "
                "pre-built SpecToolset / SpecCapability as service_specs=: the toolset "
                "carries its own docstring_descriptions, so set it there."
            )
        if self._spec_capability is None and self._service_specs:
            _reject_unguarded_specs(self._service_specs)
        if self._spec_capability is not None:
            _reject_spec_name_collisions(self._service_specs or {}, registry, self._mcp_server)
        self._step_store = step_store
        self._deps_factory = deps_factory
        _refuse_authoring_without_a_model(routine_authoring, routine_model)
        if routine_card_text is not None and not routine_authoring:
            raise ImproperlyConfigured(
                "AGUIServer(routine_card_text=) needs routine_authoring=True: it words the cards "
                "of the agent's routine tools"
            )
        self._routine_model = routine_model
        self._routine_authoring = routine_authoring
        self._routine_card_text = routine_card_text
        self._routine_editor = (
            None if routine_model is None else self._mount_routines(routine_model)
        )
        if named_agent_editor and named_agents is None:
            raise ImproperlyConfigured("AGUIServer(named_agent_editor=True) needs named_agents=")
        self._named_agent_editor = named_agent_editor
        self._named_agents_view: Any = (
            None
            if named_agents is None
            else self._mount_named_agents(
                named_agents,
                editable=named_agent_editor,
                others={"work_items": work_items, "routine_model": routine_model},
            )
        )
        self._queued = self._queued_start(firing_queue)
        self._fork_queued = (
            None
            if firing_queue is None
            else self._queued_start(
                UnstoredQueue(firing_queue, self._conversation_store, self.headless_request)
            )
        )
        self._route_names: tuple[str, ...] | None = None
        self._threads_view = (
            None
            if isinstance(self._conversation_store, NullConversationStore)
            else ThreadsView(
                self._conversation_store,
                config=self._config,
                thread_activity_source=thread_activity_source,
                run_store=run_store,
                mount=MountIdentity(id=id, name=name, description=description),
                routine_model=routine_model,
                child_threads=child_threads,
                resumable=step_store is not None,
                **self._policy,
            )
        )
        self._view = DjangoAGUIView(
            registry,
            model=model,
            instructions=instructions,
            model_for_request=model_for_request,
            instructions_for_request=instructions_for_request,
            audit_logger=audit_logger,
            toolsets=toolsets,
            capabilities=capabilities,
            agent_factory=agent_factory,
            mcp_server=mcp_server,
            service_specs=self._service_specs,
            spec_capability=self._spec_capability,
            spec_source=self._spec_source,
            spec_docstring_descriptions=spec_docstring_descriptions,
            provider=provider,
            attachment_store=self._attachment_store,
            conversation_store=self._conversation_store,
            step_store=self._step_store,
            deps_factory=self._deps_factory,
            throttle=throttle,
            headless_throttle=headless_throttle,
            before_run=before_run,
            config=self._config,
            run_store=run_store,
            agent_id=id,
            inbound_queue=inbound_queue,
            child_spend=child_spend,
            queued=self._queued,
            waker=self._page_waker,
            connectors=connectors,
            guides=self._guides,
            guide_budget=guide_budget,
            guide_visible=guide_visible,
            widget_toolset=None if widgets is None else self._widget_toolset,
            routine_toolset=self._routine_toolset if routine_authoring else None,
            mentions=self._mentions,
            work_items=work_items,
            acting_routines=_acting_routines(routine_model, work_items),
            **self._policy,
        )
        self._refuse_routine_tool_names()
        self._widgets_view: Any = None if widgets is None else self._mount_widgets(widgets)

    def _mount_skill_policy(
        self, policy: Any, capabilities: list[Any] | None, *, editor: bool, authoring: bool
    ) -> list[Any]:
        from django_ag_ui.skills.skill_editor_view import SkillEditorView  # noqa: PLC0415 - needs the app registry
        from django_ag_ui.skills.utils import ReservingPolicy, StoredSkillsForRun  # noqa: PLC0415 - needs the app registry

        guide_names = [guide.name for guide in self._guides]
        registered = [spec.name for spec in self._skills or ()]
        self._skill_policy = ReservingPolicy(policy, [*registered, *guide_names])
        if editor:
            self._skill_editor = SkillEditorView(self._skill_policy, **self._policy)
        stored = StoredSkillsForRun(self._skill_policy, authoring=authoring, exclude=guide_names)
        return [stored, *(capabilities or [])]

    def _mount_routines(self, model: Any) -> Any:
        try:
            from django_ag_ui.routines.routine_editor_view import RoutineEditorView  # noqa: PLC0415 - needs the app registry
        except ImportError as error:
            raise ImportError(
                "AGUIServer(routine_model=...) requires django-service-specs: "
                "install django-ag-ui[specs]"
            ) from error

        if self.id is None:
            raise ImproperlyConfigured("AGUIServer(routine_model=) needs id=: a routine names it")
        if model.routine_policy() is None:
            raise ImproperlyConfigured(
                f"AGUIServer(routine_model={model.__name__}) has no routine_policy()"
            )

        return RoutineEditorView(
            model,
            agent_id=self.id,
            guard=self._routine_guard(),
            tool_defs=self._grantable_tool_defs,
            conversation_store=self._conversation_store,
            thread_list_limit=self._config.thread_list_limit,
            step_store=self._step_store,
            **self._policy,
        )

    def _grantable_tool_defs(self, request: HttpRequest) -> list[Any]:
        """What a routine may be granted, and a named agent for its own work."""
        from django_ag_ui.routines.utils import grantable_tool_defs  # noqa: PLC0415 - needs the app registry

        return grantable_tool_defs(
            self._registry,
            request,
            mcp_server=self._mcp_server,
            service_specs=self._service_specs,
        )

    def _mount_named_agents(self, model: Any, *, editable: bool, others: Mapping[str, Any]) -> Any:
        """The view of ``named_agents=``; ``others`` are the settings whose rows name an agent."""
        try:
            from django_ag_ui.named_agents.named_agent_editor_view import (  # noqa: PLC0415 - needs the app registry
                NamedAgentEditorView,
            )
        except ImportError as error:
            raise ImportError(
                "AGUIServer(named_agents=...) requires django-service-specs: "
                "install django-ag-ui[specs]"
            ) from error

        if self.id is None:
            raise ImproperlyConfigured("AGUIServer(named_agents=) needs id=: an agent names it")
        for setting, other in others.items():
            agents = None if other is None else other.named_agent_model()
            if agents is not None and agents is not model:
                raise ImproperlyConfigured(
                    f"AGUIServer(named_agents=, {setting}=) name two models: {model.__name__}, and "
                    f"{agents.__name__} in named_agent_model()"
                )
        return NamedAgentEditorView(
            model,
            agent_id=self.id,
            guard=self._routine_guard(),
            tool_defs=self._grantable_tool_defs,
            editable=editable,
            mentions=self._mentions,
            **self._policy,
        )

    def _routine_guard(self) -> ToolGuard:
        """The guard that pins a routine's grants, the same for the editor and the agent's tools."""
        return ToolGuard(self._registry, config=self._config.tool_guard)

    def _routine_toolset(self, request: HttpRequest) -> Any:
        from django_spec_agents.routines import authoring_toolset  # noqa: PLC0415 - needs the app registry

        from django_ag_ui.routines.utils import announce_routine_written  # noqa: PLC0415 - needs the app registry

        assert self.id is not None
        return authoring_toolset(
            self._routine_model.routine_policy(),
            request,
            agent_id=self.id,
            guard=self._routine_guard(),
            on_write=announce_routine_written,
            card_text=self._routine_card_text,
        )

    def _routine_tool_names(self) -> frozenset[str]:
        if not self._routine_authoring:
            return frozenset()
        from django_spec_agents.routines import ROUTINE_AUTHORING_TOOLS  # noqa: PLC0415 - needs the app registry

        return ROUTINE_AUTHORING_TOOLS

    def _refuse_routine_tool_names(self) -> None:
        taken = sorted(self._view._configured_tool_names() & self._routine_tool_names())
        if taken:
            raise ImproperlyConfigured(
                f"AGUIServer(routine_authoring=True) adds tools this mount already has: {taken}"
            )

    def _mount_widgets(self, mount: Any) -> Any:
        from django_ag_ui.widgets.widgets_view import WidgetsView  # noqa: PLC0415 - needs the app registry

        if self._step_store is None:
            raise ImproperlyConfigured(
                "AGUIServer(widgets=) needs step_store=: a save reads the surface from its run"
            )
        if mount.model.widget_policy() is None:
            raise ImproperlyConfigured(
                f"AGUIServer(widgets=) has {mount.model.__name__}, which has no widget_policy()"
            )
        self._view.require_recipe_model()
        return WidgetsView(
            mount,
            namespace=self._namespace,
            step_store=self._step_store,
            tools=lambda request: self._view.viewer_tools(request, mount.client_tools),
            model=self._view.recipe_model,
            files=self._attachment_store,
            **self._policy,
        )

    def _widget_toolset(
        self, request: HttpRequest, run_input: Any, message_history: Any, updates: bool
    ) -> Any:
        """Asked by a run, since the widgets view is built after the view that runs it."""
        return self._widgets_view._toolset(request, run_input, message_history, updates)

    def _queued_start(self, queue: FiringQueue | None) -> QueuedBrowserStart | None:
        if queue is None:
            return None
        timeout = self._config.run_timeout_seconds
        if not timeout:
            raise ImproperlyConfigured(
                f"AGUIServer(id={self.id!r}, firing_queue=) needs run_timeout_seconds"
            )
        self.check_headless()
        assert self.id is not None and self._run_store is not None
        return QueuedBrowserStart(
            queue, self._run_store, agent_id=self.id, timeout=timeout, inbox_mark=self.inbox_mark
        )

    def headless_request(self, principal: Any) -> HttpRequest:
        """The request a headless run's seams see: ``user=principal``, and no session.

        Every per-run seam (the stores, ``deps_factory``, the MCP bridge, ``step_store``)
        takes a request, so a run started on the server gets this one. Override it when
        a hook reads state your middleware sets.

        It has no posted input: ``body`` and ``read()`` give ``b""`` and ``POST`` is empty.
        An empty body still fails ``json.loads``, so a hook that parses it checks first.
        """
        request = HttpRequest()
        request._stream = BytesIO()
        request._body = b""
        request.method = "POST"
        request.path = "/"
        request.user = principal
        request.META["REMOTE_ADDR"] = None
        return request

    def check_guides(self) -> list[Any]:
        """The ``check_guides`` errors for this mount's guides; register it as a Django check.

        A guide may name the host's registry, MCP and spec tools, ``read_attachment`` with an
        attachment store, the A2UI tool when enabled, the routine tools with
        ``routine_authoring``, and ``guide_client_tools``.
        """
        from django_spec_agents.guides import DEFAULT_GUIDE_BUDGET, check_guides  # noqa: PLC0415 - needs the app registry

        names = self._view._declared_tool_names() | self._guide_client_tools
        if not isinstance(self._attachment_store, NullAttachmentStore):
            names |= {"read_attachment"}
        if self._config.a2ui_enabled:
            names |= {A2UI_RENDER_TOOL_NAME}
        names |= self._routine_tool_names()
        budget = DEFAULT_GUIDE_BUDGET if self._guide_budget is None else self._guide_budget
        return check_guides(
            self._guides,
            tool_names=names,
            reserved_names=[spec.name for spec in self._skills or ()],
            budget=budget,
        )

    def check_headless(self) -> None:
        """Refuse, at startup, a mount a headless run cannot be owned through."""
        store = self._conversation_store
        problems = [
            reason
            for reason, refused in (
                ("it has no id=", self.id is None),
                ("it has no run_store=", self._run_store is None),
                ("it has no step_store=", self._step_store is None),
                ("its conversation store keeps nothing", isinstance(store, NullConversationStore)),
                (
                    "its conversation store needs a browser session",
                    isinstance(store, DjangoSessionConversationStore)
                    or self._needs_a_scoped_session(),
                ),
            )
            if refused
        ]
        if problems:
            raise ImproperlyConfigured(
                f"AGUIServer(id={self.id!r}) cannot run headless: {'; '.join(problems)}."
            )

    async def start_headless(
        self,
        request: HttpRequest,
        run_input: Any,
        *,
        timeout: float,
        capabilities: Sequence[Any] = (),
        parent: ThreadRef | None = None,
        lineage: ChildLineageRecord | None = None,
        adopt: bool = False,
        answers: Mapping[str, str] | None = None,
        parent_run_id: str | None = None,
        routine_id: str | None = None,
        after_finish: Callable[[RunOutcome], Awaitable[None]] | None = None,
        outlives_caller: bool = False,
    ) -> RunOwner:
        """Start ``run_input`` with no response once it holds the thread, after its history."""
        await self._check_child(request, run_input.thread_id, lineage)

        view = self._view

        async def prepare(claimed: Any) -> tuple[Any, list[Any], bool]:
            thread_id, run_id = claimed.thread_id, claimed.run_id
            held = adopt and await self._queued_on_stored(request, run_id)
            links = (parent, lineage, routine_id)
            conversation = await self._link(request, thread_id, *links, held=held)
            if held and conversation is None:
                raise LookupError(f"thread {thread_id!r} was deleted")
            stored_lineage = view.child_capabilities(conversation)
            stored = [] if conversation is None else read_row(conversation)
            history, _ = split_saved_run(stored)
            filled = claimed.model_copy(update={"messages": [*history, *claimed.messages]})
            own = await stored_for_caller(self._conversation_store, conversation, request)
            return filled, stored_lineage, own

        return await view.start_headless(
            request,
            run_input,
            timeout=timeout,
            capabilities=capabilities,
            prepare=prepare,
            adopt=adopt,
            answers=answers,
            parent_run_id=parent_run_id,
            after_finish=after_finish,
            outlives_caller=outlives_caller,
        )

    async def claim_queued(
        self,
        request: HttpRequest,
        run_input: Any,
        *,
        lease: timedelta,
        parent: ThreadRef | None = None,
        lineage: ChildLineageRecord | None = None,
        routine_id: str | None = None,
        inbox_mark: int | None = None,
        answers: Collection[str] | None = None,
    ) -> bool:
        """Claim the thread for a worker's run, saving its links and mark; ``True`` if a park."""
        thread_id, run_id = run_input.thread_id, run_input.run_id
        await self._check_child(request, thread_id, lineage)
        store = self._run_store
        assert store is not None
        parked = await claim_headless(
            store,
            thread_id,
            run_id,
            request=request,
            lease=lease,
            answers=answers,
            admit=self._view.admit_headless,
        )
        try:
            thread = await self._link(request, thread_id, parent, lineage, routine_id)
            kept: dict[str, Any] = {} if inbox_mark is None else {"inbox_mark": inbox_mark}
            if await stored_for_caller(self._conversation_store, thread, request):
                kept[THREAD_STORED] = True
            if kept:
                await store.append(run_id, [queued_record(kept)], request=request)
        except BaseException:
            await self.abandon_queued(request, thread_id, run_id, release=parked)
            raise
        return parked

    async def take_up_queued(self, request: HttpRequest, thread_id: str, run_id: str) -> bool:
        """Renew a queued run's claim for the worker.

        ``False`` if the run was cancelled, or its thread was deleted since it was enqueued: it is
        then finished as cancelled.
        """
        store = self._run_store
        assert store is not None
        if not await store.renew(thread_id, run_id, request=request, lease=RUN_LEASE):
            raise ClaimLapsedError(thread_id, run_id)
        state = await store.get(thread_id, request=request)
        cancelled = state is not None and state.cancel_requested
        if cancelled or (
            await self._queued_on_stored(request, run_id)
            and not await self._conversation_store.exists(thread_id, request=request)
        ):
            await store.finish(thread_id, run_id, RunOutcome.CANCELLED, request=request)
            return False
        return True

    async def _queued_on_stored(self, request: HttpRequest, run_id: str) -> bool:
        """Whether the run's thread was stored as it was enqueued; an older release kept no word."""
        assert self._run_store is not None
        kept = await kept_for_worker(self._run_store, run_id, request)
        return kept is not None and kept.get(THREAD_STORED) is True

    async def queued_input(self, request: HttpRequest, run_id: str) -> StoredBrowserInput | None:
        """The input a queued browser start kept for ``run_id``; ``None`` for any other run."""
        assert self._run_store is not None
        return await QueuedBrowserStart.stored(self._run_store, run_id, request)

    async def queued_mark(self, request: HttpRequest, run_id: str) -> int | None:
        """The inbox mark a queued start took for ``run_id`` when enqueued; ``None`` if none."""
        assert self._run_store is not None
        kept = await kept_for_worker(self._run_store, run_id, request)
        return None if kept is None else kept.get("inbox_mark")

    async def start_queued(
        self,
        request: HttpRequest,
        stored: StoredBrowserInput,
        *,
        timeout: float,
        after_finish: Callable[[RunOutcome], Awaitable[None]] | None = None,
    ) -> RunOwner:
        """Start a queued browser start's kept input on the claim the worker took up."""
        return await self._view.start_queued(
            request, stored, timeout=timeout, after_finish=after_finish
        )

    async def abandon_queued(
        self, request: HttpRequest, thread_id: str, run_id: str, *, release: bool = False
    ) -> None:
        """Give back a queued run's claim: an error, or released, keeping a park it resumed."""
        assert self._run_store is not None
        if release:
            await give_back(self._run_store, thread_id, run_id, request=request)
        else:
            await self._run_store.finish(thread_id, run_id, RunOutcome.ERROR, request=request)

    async def inbox_mark(self, request: HttpRequest, thread_id: str) -> int | None:
        """The id of the thread's newest pending message, ``0`` for none; ``None`` with no queue."""
        queue = self._inner_queue()
        if queue is None:
            return None
        assert self.id is not None
        pending = await queue.pending(ThreadRef(thread_id, self.id), request=request)
        return max((message.id for message in pending), default=0)

    async def wake(
        self,
        request: HttpRequest,
        thread_id: str,
        *,
        after: int,
        runner: HeadlessRunner,
        timeout: float,
    ) -> None:
        """Wake the thread for mail newer than ``after``; unread older mail would wake forever."""
        queue = self._inner_queue()
        assert queue is not None and self.id is not None and self._run_store is not None
        thread = ThreadRef(thread_id, self.id)
        if not await queue.pending(thread, request=request, after=after):
            return
        store = self._conversation_store
        await wake_thread(
            thread,
            request=request,
            runner=runner,
            runs=self._run_store,
            queue=queue,
            timeout=timeout,
            conversations=None if isinstance(store, NullConversationStore) else store,
        )

    async def waker(
        self,
        request: HttpRequest,
        thread_id: str,
        *,
        runner: HeadlessRunner,
        timeout: float,
        kept: int | None = None,
        lineage: ChildLineageRecord | None = None,
    ) -> Callable[[RunOutcome], Awaitable[None]] | None:
        """Wake for mail past ``kept``, the enqueue's mark, unless a delete took its limits."""
        mark = await self.inbox_mark(request, thread_id)
        if mark is None:
            return None
        after = mark if kept is None else kept
        bounded = lineage is not None or await self._is_bounded(request, thread_id)

        async def wake(outcome: RunOutcome) -> None:
            if outcome is RunOutcome.ERROR:
                return
            if not bounded or await self._is_bounded(request, thread_id):
                await self.wake(request, thread_id, after=after, runner=runner, timeout=timeout)

        return wake

    async def _is_bounded(self, request: HttpRequest, thread_id: str) -> bool:
        """Whether the stored thread carries a lineage, which limits its runs."""
        stored = await self._conversation_store.load(thread_id, request=request)
        return stored is not None and stored.lineage is not None

    async def _page_waker(
        self, request: HttpRequest, thread_id: str
    ) -> Callable[[RunOutcome], Awaitable[None]] | None:
        """A page run's waker, through its waking queue's runner; ``None`` without that queue."""
        queue = self._inbound_queue
        if not isinstance(queue, WakingInboundQueue):
            return None
        return await self.waker(request, thread_id, runner=queue.runner, timeout=queue.timeout)

    def _inner_queue(self) -> InboundQueue | None:
        # Unwrapped: wake_thread holds its claim until start returns, acks after, enqueues nothing.
        queue = self._inbound_queue
        return queue.queue if isinstance(queue, WakingInboundQueue) else queue

    async def _check_child(
        self, request: HttpRequest, thread_id: str, lineage: ChildLineageRecord | None
    ) -> None:
        """Refuse, before the claim, a start this mount cannot bound as its thread needs."""
        if lineage is None:
            await self._view.refuse_work_item_thread(request, thread_id)
            return
        if self._inbound_queue is None:
            raise ImproperlyConfigured(
                f"mount {self.id!r} has no inbound_queue=, so it cannot run a child session"
            )
        self._view.check_chain(lineage)

    async def _link(
        self,
        request: HttpRequest,
        thread_id: str,
        parent: ThreadRef | None,
        lineage: ChildLineageRecord | None,
        routine_id: str | None,
        *,
        held: bool = False,
    ) -> Conversation | None:
        store = self._conversation_store
        conversation = await store.load(thread_id, request=request)
        # routine_id: test_a_firing_names_its_routine_on_its_thread_and_later_runs_keep_it
        if parent is None and lineage is None and routine_id is None:
            return conversation

        def linked(thread: Conversation) -> Conversation:
            return dataclasses.replace(
                thread,
                parent=parent or thread.parent,
                lineage=lineage or thread.lineage,
                routine_id=routine_id or thread.routine_id,
            )

        save_existing = getattr(store, "save_existing", None)
        if conversation is not None and callable(save_existing):
            links = {"parent": parent, "lineage": lineage, "routine_id": routine_id}
            written, conversation = await self._save_link(
                request, save_existing, conversation, links, held
            )
            if written is not None:
                return linked(written)
        if conversation is None and held:
            return None
        if conversation is None:
            conversation = Conversation(thread_id, messages=[], owner_id=owner_id_for(request))
        await store.save(linked(conversation), request=request)
        return linked(conversation)

    async def _save_link(
        self,
        request: HttpRequest,
        save_existing: Callable[..., Awaitable[bool]],
        read: Conversation,
        links: dict[str, Any],
        held: bool,
    ) -> tuple[Conversation | None, Conversation | None]:
        """The thread written on, or else the one to save plainly: it is gone, or never holds."""
        for _ in range(_LINK_TRIES):
            given = dataclasses.replace(read, **links)
            if await save_existing(given, request=request, unchanged_since=read):
                return read, None
            now = await self._conversation_store.load(read.thread_id, request=request)
            if now is None:
                return None, None if held else dataclasses.replace(read, messages=[])
            if now.messages == read.messages:
                return None, now
            read = now
        raise RuntimeError(f"thread {read.thread_id!r} changed at every try to link it")

    async def request_cancel(self, thread_id: str, *, request: HttpRequest) -> bool:
        """Record a cancel for the thread's live run, for its owner to act on."""
        assert self._run_store is not None
        return await self._run_store.request_cancel(thread_id, request=request)

    @property
    def unlinks(self) -> bool:
        """Whether this mount's conversation store can clear a thread's parent link."""
        return callable(getattr(self._conversation_store, "unlink_parent", None))

    async def unlink_parent(self, thread_id: str, *, request: HttpRequest) -> None:
        """Clear the thread's ``parent`` and ``lineage``, leaving an ordinary thread."""
        store = cast("UnlinkableConversationStore", self._conversation_store)
        await store.unlink_parent(thread_id, request=request)

    async def delete_conversation(self, thread_id: str, *, request: HttpRequest) -> None:
        """Delete the thread from this mount's conversation store."""
        await self._conversation_store.delete(thread_id, request=request)

    @property
    def namespace(self) -> str:
        """The URL namespace this mount's routes reverse in (``reverse(f"{ns}:threads")``)."""
        return self._namespace

    @property
    def conversation_store(self) -> ConversationStore:
        """The conversation store this mount lists, loads and saves threads through."""
        return self._conversation_store

    def routes(self) -> tuple[str, ...]:
        """The names of the routes this mount serves, in mount order (see "What gets mounted")."""
        if self._route_names is None:
            names = (pattern.name for pattern in self._build_patterns())
            self._route_names = tuple(name for name in names if name is not None)
        return self._route_names

    def agent_capabilities(self) -> AgentCapabilities:
        """What this mount declares of AG-UI's ``AgentCapabilities``, each from its configuration.

        [`AgentsDirectory`][django_ag_ui.AgentsDirectory] serves it as each entry's
        ``capabilities``. A declaration is informative and the event stream stays
        authoritative; what the mount cannot know is left out, which the protocol reads as
        "not declared", never as "unsupported":

        - ``transport``: ``streaming`` always; ``resumable`` with a ``run_store`` (its
          ``threads/<id>/events/?after=`` replays an authenticated run's log) and a run
          timeout, without which a run that asks to detach is cancelled on disconnect.
        - ``tools``: ``supported`` and ``clientProvided``, the tools a browser run posts.
        - ``humanInTheLoop``: ``supported``, ``approvals`` and ``interrupts`` when the tool
          guard is enabled and no ``agent_factory`` replaces the agent it is composed into,
          or with ``routine_authoring`` (whose writes always ask) or ``connectors`` (whose
          tools ask unless always allowed), each composed into a run beside any factory.
        - ``reasoning``: ``supported: false`` when ``forward_reasoning`` is off, since every
          reasoning event is dropped; with it on, whether any arrive is the model's.
        - ``multimodal``: ``input.file`` when ``attachments/`` is mounted and
          ``attachment_allowed_types`` is empty, since a listed type refuses the rest.
        - ``multiAgent``: ``supported`` with an ``inbound_queue``, its threads run as child
          sessions; ``child_threads`` only lists children, so declares nothing.
        - ``execution``: ``maxExecutionTime``, ``run_timeout_seconds`` in milliseconds.
        - ``identity``: ``name`` and ``description``.

        A host that knows more (sub-agents passed in ``capabilities=``, a guard it composed)
        overrides this in a subclass, starting from ``super()``; see
        [Adding what the mount cannot see](agents-directory.md#adding-what-the-mount-cannot-see).
        """
        config = self._config
        routes = self.routes()
        # Sides: ids of test_each_declaration_follows_...; routines: ..._with_the_setting_and_...
        guarded = config.tool_guard.enabled and self._agent_factory is None
        timeout = config.run_timeout_seconds
        known = self.name is not None or self.description is not None
        any_file = "attachments" in routes and not config.attachment_allowed_types
        return AgentCapabilities(
            identity=IdentityCapabilities(name=self.name, description=self.description)
            if known
            else None,
            transport=TransportCapabilities(
                streaming=True, resumable="thread_events" in routes and bool(timeout)
            ),
            tools=ToolsCapabilities(supported=True, client_provided=True),
            multi_agent=MultiAgentCapabilities(supported=True)
            if self._inbound_queue is not None
            else None,
            reasoning=None if config.forward_reasoning else ReasoningCapabilities(supported=False),
            multimodal=MultimodalCapabilities(input=MultimodalInputCapabilities(file=True))
            if any_file
            else None,
            execution=ExecutionCapabilities(max_execution_time=math.ceil(timeout * 1000))
            if timeout
            else None,
            human_in_the_loop=HumanInTheLoopCapabilities(
                supported=True, approvals=True, interrupts=True
            )
            if guarded or self._routine_authoring or self._connectors is not None
            else None,
        )

    def capabilities_document(self) -> dict[str, Any]:
        """The ``capabilities/`` body: ``agent_capabilities()`` plus the contract keys."""
        routes = set(self.routes())
        surfaces = [name for name, route in SURFACE_ROUTES if route in routes]
        declared = self.agent_capabilities().model_dump(
            mode="json", by_alias=True, exclude_none=True
        )
        declared.pop("maxContextChars", None)
        contract: dict[str, Any] = {"contractVersion": CONTRACT_VERSION, "surfaces": surfaces}
        run_context = self._config.run_context
        if run_context.client_context and run_context.max_chars >= 1:
            contract["maxContextChars"] = run_context.max_chars
        return declared | contract

    async def admits(self, request: HttpRequest) -> int | None:
        """The deny status this mount's own policy answers ``request`` with, or ``None``.

        The policy runs on a shallow copy, so a ``get_user`` assigning ``request.user``
        never leaks into another mount's check of the same request.
        """
        return await self._admitted(copy.copy(request))

    async def thread_rows(
        self, request: HttpRequest, *, limit: int | None = None
    ) -> list[dict[str, Any]] | int:
        """This mount's ``threads/`` rows for ``request``, each with ``agent_id``, or a deny status.

        The policy and the list run on this mount's own copy of ``request``, as
        [`admits`][django_ag_ui.AGUIServer.admits] does. ``limit`` is clamped to the
        mount's ``thread_list_limit``, which is also the default. A mount without a live
        conversation store admits the caller and lists nothing.
        """
        own = copy.copy(request)
        deny = await self._admitted(own)
        if deny is not None:
            return deny
        if self._threads_view is None:
            return []
        cap = self._config.thread_list_limit
        try:
            body = await self._threads_view.list_body(
                own, cap if limit is None else min(limit, cap)
            )
        except AnonymousOperationError:
            return 403
        return [row | {"agent_id": self.id} for row in body["threads"]]

    async def _admitted(self, request: HttpRequest) -> int | None:
        policy = {key: value for key, value in self._policy.items() if key != "csrf_exempt"}
        return await aauthorize(request, **policy)

    @property
    def urls(self) -> tuple[list[URLPattern], str, str]:
        """The namespaced ``(patterns, app_name, namespace)`` triple ``path()`` mounts.

        Mounts directly at any prefix — ``path("agent/", server.urls)``, no
        ``include()`` — exactly like ``admin.site.urls``. Every route name listed
        under "What gets mounted" reverses within the namespace, as
        ``reverse("<namespace>:endpoint")`` and so on.
        """
        return self._build_patterns(), self._namespace, self._namespace

    def _events_view(self, run_store: RunStore) -> EventsView:
        return EventsView(
            run_store,
            self._conversation_store,
            config=self._config,
            live_runs=self._view.live_runs,
            thread_activity_source=self._thread_activity_source,
            **self._policy,
        )

    def _session_store_warnings(self) -> list[CheckMessage]:
        if not self._in_session(self._conversation_store):
            return []
        return [
            CheckWarning(
                f"AGUIServer {self.namespace!r}: DjangoSessionConversationStore never keeps a "
                "chat's thread, because Django saves the session before the run ends, so the "
                "thread is gone after every run.",
                hint="Use a store that writes to a model, such as DefaultConversationStore of "
                "django_spec_agents.contrib.store, or silence "
                f"{SESSION_THREADS_CHECK_ID} when a subclass saves the session itself.",
                id=SESSION_THREADS_CHECK_ID,
            )
        ]

    def _needs_a_scoped_session(self) -> bool:
        """Whether no session reaches the scoped session store; a subclass of either may route."""
        given = getattr(self.headless_request, "__func__", None) is not AGUIServer.headless_request
        inner: object = self._conversation_store
        while type(inner) is ScopedConversationStore:
            inner = getattr(inner, "_inner", None)
        return type(inner) is DjangoSessionConversationStore and not given

    @staticmethod
    def _under_scopes(store: object) -> object:
        while isinstance(store, ScopedConversationStore):
            store = getattr(store, "_inner", None)
        return store

    def _in_session(self, store: object) -> bool:
        """Whether ``store`` writes to the session, also under the scope the docs put over it."""
        return isinstance(self._under_scopes(store), DjangoSessionConversationStore)

    def _build_patterns(self) -> list[URLPattern]:
        endpoint = path("", self._view, name="endpoint")
        patterns: list[URLPattern] = [
            CheckedPattern(endpoint, self._session_store_warnings),
            path(
                "tools/",
                ToolsView(
                    self._registry,
                    mcp_server=self._mcp_server,
                    service_specs=self._service_specs,
                    spec_capability=self._spec_capability,
                    routine_toolset=self._view._routine_toolset,
                    **self._policy,
                ),
                name="tools",
            ),
            path(
                "mcp-apps/",
                MCPAppsView(
                    lambda: self._view._agent().toolsets,
                    mcp_server=self._mcp_server,
                    claimed_names=self._view._registry_names,
                    connectors=self._connectors,
                    audit_logger=self._view._resolve_audit_logger(),
                    throttle=self._mcp_apps_throttle,
                    **self._policy,
                ),
                name="mcp_apps",
            ),
            path(
                "capabilities/",
                CapabilitiesView(self.capabilities_document, **self._policy),
                name="capabilities",
            ),
        ]
        if self._step_store is not None:
            # One mechanism, but a fork may not land on a stored thread, its run's own included.
            patterns.append(
                path("resume/<str:resume_from>/", self._view, name="resume"),
            )
            patterns.append(
                path(
                    "fork/<str:resume_from>/",
                    ForkView(self._view, queued=self._fork_queued),
                    name="fork",
                ),
            )
            patterns.append(
                path(
                    "runs/",
                    RunsView(self._step_store, config=self._config, **self._policy),
                    name="runs",
                ),
            )
        if self._skills is not None or self._skill_policy is not None:
            catalog = SkillsView(self._skills, policy=self._skill_policy, **self._policy)
            patterns.append(path("skills/", catalog, name="skills"))
        if self._skill_editor is not None:
            editor = self._skill_editor
            patterns.append(path("skills/editor/", editor, name="skill_editor"))
            patterns.append(path("skills/editor/<str:skill_id>/", editor, name="skill_editor_item"))
        if self._routine_editor is not None:
            routines = self._routine_editor
            patterns.append(path("routines/", routines, name="routines"))
            patterns.append(path("routines/<str:routine_id>/", routines, name="routine"))
            for action in ("run", "runs"):
                patterns.append(
                    path(
                        f"routines/<str:routine_id>/{action}/",
                        routines,
                        {"action": action},
                        name=f"routine_{action}",
                    )
                )
        patterns += self._connector_patterns()
        if self._widgets_view is not None:
            widgets, item = self._widgets_view, "widgets/<str:widget_id>/"
            patterns.append(path("widgets/", widgets, name="widgets"))
            patterns.append(path(item, widgets, name="widget"))
            for action in ("refresh", "actions", "pin"):
                patterns.append(
                    path(f"{item}{action}/", widgets, {"action": action}, name=f"widget_{action}")
                )
        if self._mentions:
            mentions = MentionsView(
                self._mentions, throttle=self._mentions_throttle, **self._policy
            )
            patterns.append(path("mentions/", mentions, name="mentions"))
        if self._named_agents_view is not None:
            agents, one = self._named_agents_view, "named-agents/<str:named_agent_id>/"
            patterns.append(path("named-agents/", agents, name="named_agents"))
            if self._named_agent_editor:
                patterns.append(path(one, agents, name="named_agent"))
        if self._threads_view is not None:
            threads_view = self._threads_view
            patterns.append(path("threads/", threads_view, name="threads"))
            patterns.append(path("threads/<str:thread_id>/", threads_view, name="thread"))
            if self._child_threads is not None:
                patterns.append(
                    path(
                        "threads/<str:thread_id>/children/",
                        threads_view,
                        {"action": "children"},
                        name="thread_children",
                    )
                )
        if self._run_store is not None:
            events_view = self._events_view(self._run_store)
            cancel_view = CancelView(self.request_cancel, **self._policy)
            patterns.append(
                path("threads/<str:thread_id>/events/", events_view, name="thread_events")
            )
            patterns.append(
                path("threads/<str:thread_id>/cancel/", cancel_view, name="thread_cancel")
            )
            task_controls = TaskControlsView(self._run_store, self._view.live_runs, **self._policy)
            patterns.append(
                path(
                    "threads/<str:thread_id>/tasks/",
                    task_controls,
                    {"action": "list"},
                    name="thread_tasks",
                )
            )
            for action in ("steer", "answer", "cancel"):
                patterns.append(
                    path(
                        f"threads/<str:thread_id>/tasks/<str:task_id>/{action}/",
                        task_controls,
                        {"action": action},
                        name=f"thread_task_{action}",
                    )
                )
            patterns.append(
                path(
                    "threads/<str:thread_id>/delegations/<str:delegation_id>/stop/",
                    task_controls,
                    {"action": "stop"},
                    name="thread_delegation_stop",
                )
            )
            if not isinstance(self._conversation_store, NullConversationStore):
                read_view = ThreadReadView(
                    self._run_store, self._conversation_store, **self._policy
                )
                patterns.append(
                    path("threads/<str:thread_id>/read/", read_view, name="thread_read")
                )
        if not isinstance(self._attachment_store, NullAttachmentStore):
            attachments_view = AttachmentsView(
                self._attachment_store, config=self._config, **self._policy
            )
            patterns.append(path("attachments/", attachments_view, name="attachments"))
            patterns.append(
                path("attachments/<str:attachment_id>/", attachments_view, name="attachment")
            )
        if not isinstance(self._transcription_backend, NullTranscriptionBackend):
            transcribe_view = TranscribeView(
                self._transcription_backend,
                config=self._config,
                throttle=self._transcribe_throttle,
                **self._policy,
            )
            patterns.append(path("transcribe/", transcribe_view, name="transcribe"))
        return patterns

    def _connector_patterns(self) -> list[URLPattern]:
        from django_ag_ui.connectors.connector_authorization_view import (  # noqa: PLC0415 - needs the app registry
            ConnectorAuthorizationView,
        )
        from django_ag_ui.connectors.connector_editor_view import ConnectorEditorView  # noqa: PLC0415 - needs the app registry
        from django_ag_ui.connectors.connector_list_view import ConnectorListView  # noqa: PLC0415 - needs the app registry

        mount = self._connectors
        if mount is None:
            return []
        authorize = ConnectorAuthorizationView(mount, callback=False, **self._policy)
        callback = ConnectorAuthorizationView(mount, callback=True, **self._policy)
        item = "connectors/<str:connector_id>/"
        available = ConnectorListView(mount, **self._policy)
        patterns = [
            path("connectors/available/", available, name="connectors_available"),
            path(f"{item}authorize/", authorize, name="connector_authorize"),
            path(f"{item}callback/", callback, name="connector_callback"),
        ]
        if self._connector_editor:
            editor = ConnectorEditorView(mount, **self._policy)
            patterns.append(path("connectors/", editor, name="connectors"))
            patterns.append(path(item, editor, name="connector"))
            patterns.append(path(f"{item}test/", editor, {"action": "test"}, name="connector_test"))
        return patterns


def _refuse_authoring_without_a_model(authoring: bool, model: Any) -> None:
    """`test_the_setting_needs_a_routine_model`, `test_a_mount_without_routines_serves_none`."""
    if authoring and model is None:
        raise ImproperlyConfigured("AGUIServer(routine_authoring=True) needs routine_model=")


def _acting_routines(routine_model: Any, work_items: Any) -> Any:
    """The routine model if its rows may have an actor; a mount looks handles up in one model."""
    agents = None if routine_model is None else routine_model.named_agent_model()
    if agents is None:
        return None
    if work_items is None or work_items.named_agent_model() is agents:
        return routine_model
    raise ImproperlyConfigured(
        "AGUIServer(routine_model=, work_items=) name two models in named_agent_model(): "
        "a handle would be looked up in the wrong one"
    )


def _checked_guides(guides: Sequence[Any], skills: SkillRegistry | None) -> tuple[Any, ...]:
    if not guides:
        return ()
    from django_spec_agents.skills.types.create_skill_name import CREATE_SKILL_NAME  # noqa: PLC0415 - needs the app registry

    taken = {CREATE_SKILL_NAME, *(spec.name for spec in skills or ())}
    seen: set[str] = set()
    for guide in guides:
        if guide.name in seen or guide.name in taken:
            raise ImproperlyConfigured(
                f"AGUIServer(guides=): the guide {guide.name!r} shares its name with another "
                "guide or a code-registered skill; two capabilities of one id cannot share a run"
            )
        seen.add(guide.name)
    return tuple(guides)


def _resolve_spec_source(
    service_specs: Any,
) -> tuple[dict[str, Any] | None, Any, Any]:
    """Split ``service_specs=`` into a mapping, a capability, and the source."""
    if service_specs is None:
        return None, None, None
    toolset = getattr(service_specs, "get_toolset", None)
    if toolset is not None:
        return dict(toolset().specs), service_specs, None
    specs = getattr(service_specs, "specs", None)
    if callable(specs):
        return dict(resolve_spec_mapping(service_specs)), None, service_specs
    if specs is None:
        return dict(service_specs), None, None
    from django_spec_agents.spec_tools import SpecCapability  # noqa: PLC0415 - optional dependency

    return dict(specs), SpecCapability.from_toolset(service_specs), None


def _reject_spec_name_collisions(
    specs: Mapping[str, Any], registry: ToolRegistry, mcp_server: Any
) -> None:
    """Refuse a pre-built toolset whose tool names this endpoint already owns."""
    claimed: dict[str, str] = {binding.spec.name: "the @tool registry" for binding in registry}
    if mcp_server is not None:
        for binding in mcp_server.tools.all():
            claimed.setdefault(binding.name, "the bridged MCP server")
    clashing = sorted(set(specs) & set(claimed))
    if not clashing:
        return
    named = ", ".join(f"{name!r} ({claimed[name]})" for name in clashing)
    raise ImproperlyConfigured(
        f"AGUIServer(service_specs=...) was given a pre-built spec toolset whose "
        f"tool name(s) this endpoint already defines: {named}. "
        "A mapping would have had the colliding names dropped in that source's "
        "favour, but a pre-built toolset is yours and is attached as-is. Rename "
        "on one side, or pass the specs as a mapping to get the old precedence."
    )


def _reject_unguarded_specs(specs: dict[str, Any]) -> None:
    """Refuse a spec that declares no ``permissions`` here, at construction."""
    try:
        from django_service_specs import kernel_spec  # noqa: PLC0415 - optional dependency
    except ImportError as error:
        raise ImportError(
            "AGUIServer(service_specs=...) requires django-service-specs: "
            "install django-ag-ui[specs]"
        ) from error

    unguarded: list[str] = []
    for name, spec in specs.items():
        try:
            compiled = kernel_spec(spec)
        except TypeError as exc:
            raise TypeError(f"AGUIServer(service_specs=...) tool {name!r}: {exc}") from exc
        if compiled.permissions is None:
            unguarded.append(name)
    if not unguarded:
        return
    names = ", ".join(repr(name) for name in sorted(unguarded))
    raise ImproperlyConfigured(
        f"AGUIServer(service_specs=...) was given spec(s) with no "
        f"permissions: {names}. A spec dispatched off HTTP has no view to "
        "supply permissions of its own, so nothing gates these calls and the "
        "model can make any of them. Declare permissions on each spec; a spec "
        "any caller may call says so with permissions=[Unrestricted()]. To "
        "migrate a large registry gradually, attach the capability yourself "
        "instead — capabilities=[SpecCapability(specs, require_permissions=False)] "
        "— which skips this server's tool-catalog registration, so tool-call "
        "cards render unlabelled."
    )


def _with_registry_prompts(config: AGUIConfig, registry: ToolRegistry) -> AGUIConfig:
    """Fold each registry tool's ``confirm=`` into the approval-prompt map."""
    from_registry = {
        binding.spec.name: binding.spec.confirm
        for binding in registry
        if binding.spec.confirm is not None
    }
    if not from_registry:
        return config
    return dataclasses.replace(
        config, approval_prompts={**from_registry, **config.approval_prompts}
    )


__all__ = ["DEFAULT_NAMESPACE", "AGUIServer"]
