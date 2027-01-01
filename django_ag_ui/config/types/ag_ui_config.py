from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from django_spec_agents import AttachmentInlineConfig
from django_spec_agents.policy.failure.types.tool_failure_config import ToolFailureConfig
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig

from django_ag_ui.config.types.a2ui_catalog import A2UICatalog
from django_ag_ui.config.types.run_context_config import RunContextConfig


@dataclass(frozen=True)
class AGUIConfig:
    """An endpoint's resolved scalar configuration.

    Every field is **already resolved** — there is no "unset" state and no
    settings lookup left to do. [`AGUIServer`][django_ag_ui.AGUIServer] builds
    one in ``__init__``
    (via [`build_ag_ui_config`][django_ag_ui.build_ag_ui_config],
    which reads ``DJANGO_AG_UI``) and threads it to the agent view and every
    sub-view.

    Resolving once is what lets two endpoints in one project differ: read at
    request time these values could only ever be global, forcing an
    ``/internal/agent`` and a ``/public/agent`` to share one tool-guard policy,
    one retry budget, one upload cap. Collaborators are not here at all — they
    are constructor arguments taking real objects.

    Do **not** construct this directly to override a field: a
    partially-specified config would silently discard the project's own
    ``DJANGO_AG_UI`` values. Use ``build_ag_ui_config(retries=3)``, which layers
    overrides over the settings.
    """

    model: Any
    """The Pydantic-AI model: a ``"provider:name"`` string (e.g.
    ``"anthropic:claude-sonnet-5-6"``) or a pre-built ``Model`` instance. May be
    ``None`` here; the agent factory raises a clear error if it is still unset
    when an agent is actually built."""

    api_key: str | None = field(repr=False)
    """API key handed to the provider when ``model`` is a ``"provider:name"``
    string, so the key comes from settings rather than the environment. Ignored
    when a ``provider`` is passed or ``model`` is already a ``Model``.

    ``repr=False`` because this record is bound to a plainly-named local on every
    path that builds an agent, so the generated ``repr`` would print the provider
    secret into the frame locals of a technical-500 page or an error-reporting
    event. Name-based scrubbing does not catch it there: the key is nested inside
    another object's ``repr`` rather than sitting in a field called ``api_key``.
    Read the attribute to use it -- only the rendering is suppressed."""

    system_prompt: str | None
    """Override for the agent's default system prompt. ``None`` uses
    [`DEFAULT_SYSTEM_PROMPT`][django_ag_ui.DEFAULT_SYSTEM_PROMPT]."""

    model_settings: dict[str, Any] | None
    """Pydantic-AI ``ModelSettings`` (e.g. ``{"temperature": 0.2}``) passed
    straight to the ``Agent``. ``None`` leaves the model defaults untouched."""

    retries: int | None
    """Default tool/output retry budget passed to the ``Agent``. ``None`` uses
    Pydantic-AI's default."""

    attachment_max_bytes: int
    """Maximum accepted upload size in bytes (server-authoritative). ``0``
    disables the cap."""

    attachment_allowed_types: tuple[str, ...]
    """Allowed (client-declared) content types for uploads. Empty accepts any."""

    attachment_inline: AttachmentInlineConfig | None
    """How much of an attachment ``read_attachment`` hands the model, or ``None``
    for the substrate's defaults.

    A separate budget from the two above, and deliberately a smaller one: those
    bound what may be *stored*, this bounds what rides in every model request for
    the rest of the run. But the two must be set together, because a file above
    this limit and below ``attachment_max_bytes`` uploads, shows a chip, and can
    never be read -- indistinguishable from success on screen. Raising the upload
    cap without raising this one widens that band."""

    manage_system_prompt: str
    """Who owns the system prompt on the wire: ``"server"`` (the agent's prompt
    is authoritative and a client-posted system message is ignored) or
    ``"client"``. ``instructions`` are always server-side regardless."""

    allow_uploaded_files: bool
    """Whether ``UploadedFile`` references in client-submitted messages are
    honoured. ``False`` drops them with a warning before they reach the agent."""

    forward_reasoning: bool
    """Whether to forward a reasoning model's chain-of-thought to the client as
    AG-UI reasoning events — a pure adapter pass-through.

    Reasoning events are emphatically *not* gated on an operator opting in, and
    the nearest counterexample is this package. A failed tool call emits a
    ``REASONING_ENCRYPTED_VALUE`` — that is where Pydantic-AI carries a
    non-success outcome — on any model whatsoever, including one that cannot
    think. It is forwarded rather than filtered because the event belongs to
    upstream and its general form carries provider continuity data. For a
    failed or denied call it repeats the outcome the ``TOOL_CALL_RESULT``
    already carried; from Pydantic-AI 2.60 a retried call emits one too, holding
    ``"outcome": "retried"``, which the result deliberately does not mirror
    because a retry carries no outcome.

    The models supply the other half. Pydantic-AI's OpenAI-compatible chat path
    builds a ``ThinkingPart`` out of whatever the provider returned in
    ``reasoning`` / ``reasoning_content``, consulting no setting at all, and its
    DeepSeek profile marks ``deepseek-reasoner`` with ``thinking_always_enabled``
    because that model cannot be told to stop. On such a provider the default
    here — ``True`` — streams a chain-of-thought to every browser with nothing
    configured and nothing asked for. Set ``False`` to keep it server-side."""

    include_usage: bool
    """Whether ``RUN_FINISHED`` carries the run's token usage, per provider and
    model, as Pydantic-AI's ``AGUIAdapter.include_usage``. Off by default, because
    each entry names the provider and model the server runs; the entries also carry
    ``totalTokens`` and the cache and reasoning counts where the provider reports them.

    Upstream adds the field only when the installed ``ag-ui-protocol`` is 1.0 or
    newer, which this package's floor guarantees, and only for a run that made
    model calls. A run that ends in ``RUN_ERROR`` carries none."""

    transcription_max_bytes: int
    """Maximum accepted audio-clip size in bytes (server-authoritative). ``0``
    disables the cap."""

    transcription_allowed_types: tuple[str, ...]
    """Allowed (client-declared) content types for voice clips. Empty accepts
    any."""

    thread_list_limit: int
    """Maximum threads the index endpoint returns in one call. A larger
    ``?limit`` is clamped to this ceiling."""

    run_list_limit: int
    """Maximum runs the run index returns in one call, newest first.

    A much tighter ceiling than ``thread_list_limit`` because the rows cost far
    more: the thread index answers from metadata alone, while every run row loads
    that run's last snapshot and holds its whole message list resident while the
    response is built. ``0`` disables the cap and restores the unbounded
    behaviour."""

    tool_guard: ToolGuardConfig
    """Server-side destructive-tool approval policy. When enabled, a
    ``ToolGuard`` capability flips destructive tools to require the AG-UI
    approval interrupt."""

    approval_prompts: Mapping[str, str]
    """Human-readable questions for gated tools, by tool name, stamped onto the
    approval interrupt as ``x-confirm``.

    The question a client would otherwise ask is the call spelled out, which is
    accurate and unreadable. A registry tool's own ``@tool(confirm=...)`` is
    folded in here by ``AGUIServer``, so this only needs entries for tools whose
    schema carries none — a spec tool reaching the agent in-process, or a bridged
    MCP tool. A tool with no entry keeps the generated question."""

    tool_failure: ToolFailureConfig
    """What an unhandled tool exception costs. On by default, so a raising tool
    fails its own call and the turn carries on rather than ending in
    ``RUN_ERROR`` with the answer so far discarded."""

    heartbeat_seconds: float
    """How long the SSE response may be silent before a comment frame is written
    into it, or ``0`` to disable the heartbeat.

    An idle-timeout proxy closes a connection with no bytes in either direction
    for N seconds, and an agent that thinks -- or waits on a slow tool call --
    for longer than N sends nothing in that window. The client sees a dead
    connection where an answer was coming. AWS ALB's ``idle_timeout``
    defaults to 60s and nginx's ``proxy_read_timeout`` to the same.

    The default of 15s is a quarter of that 60, deliberately: the beat is a
    coroutine on the same event loop as the run, so a tool that blocks the loop
    delays it, and at 15s three consecutive beats can be lost before the tightest
    common timeout is reached. A silent ten-minute run costs 40 frames of 26
    bytes.

    ``0`` disables it, which also skips the wrapper entirely -- an endpoint that
    is not behind a proxy pays nothing for this."""

    run_timeout_seconds: float | None
    """The longest a run may take, in seconds, or ``None`` for no bound.

    Passed as ``timeout=`` to every run. A run that passes it is cancelled, ends with
    ``RUN_FINISHED`` (carrying a ``cancelled`` outcome for an answer, a headless run or a
    client that declared AG-UI 1.0, bare for any other), and keeps the partial transcript.
    ``None`` and ``0`` mean no bound."""

    run_context: RunContextConfig
    """What client-supplied context reaches the model: the host page's own
    ``RunAgentInput.context`` entries and the attachment refs riding the posted
    messages, fenced and labelled as data, capped by a character ceiling."""

    a2ui_enabled: bool = False
    """Whether a run may render A2UI surfaces: the ``render_a2ui`` tool, offered
    when the client posts its catalog, and the action stage turning a surface's
    ``forwardedProps.a2uiAction`` into a user turn. Off by default; needs the
    ``[a2ui]`` extra. Defaulted, like ``RunContextConfig.delivery``, so an existing
    direct construction of this record still builds."""

    a2ui_catalog: A2UICatalog | None = None
    """The catalog a headless run draws with, since no page posts one: the document the
    pages register, or a callable taking the request that returns it, or ``None`` for a
    run that may not draw. A catalog the run already carries wins. Without it, headless
    runs are not offered ``render_a2ui`` (``A2UI["CATALOG"]``)."""

    live_reattach: bool = True
    """Whether a reattach (``threads/<id>/events/``) served by the process that owns
    the run follows it from memory after the replay, rather than reading the run
    store. On by default; a miss, such as another worker's run, reads the store
    either way, so turn it off only where it never hits (``LIVE_REATTACH``)."""

    widget_compiler_model: Any = None
    """The model that writes a live widget's recipe when it is saved
    (``WIDGET_COMPILER_MODEL``): what ``model`` takes. ``None`` uses the model the
    caller's runs use."""

    preserve_file_data: bool = False
    """Whether a file the model makes is streamed and stored, as Pydantic-AI's
    ``AGUIAdapter.preserve_file_data`` (``PRESERVE_FILE_DATA``). Each one becomes a
    ``pydantic_ai_file`` activity holding the file as a base64 ``data:`` URL. Off by
    default, when a file the model makes reaches neither the client nor the thread."""

    store_file_data: bool = True
    """Whether the stored thread keeps those files (``STORE_FILE_DATA``). ``False``
    takes each ``pydantic_ai_file`` activity out of a thread when it is saved, so a
    file is streamed and not kept. A reference to a provider's uploaded file holds no
    bytes and stays either way."""


__all__ = ["AGUIConfig"]
