# Key concepts

This page explains the moving parts behind the [Quickstart](quickstart.md). For
exact signatures, see the [API reference](api.md).

## The tool registry and `@tool`

A [`ToolRegistry`][django_ag_ui.ToolRegistry] is an ordered, named collection of
server-side tools. **State lives on the instance** — a
[`DjangoAGUIView`][django_ag_ui.DjangoAGUIView] holds one, and tests build a
fresh registry per scenario. There is no module-level global registry.

Each tool is a [`ToolSpec`][django_ag_ui.ToolSpec]: a frozen dataclass bundling
the callable with its `name`, `description`, a `destructive` flag, a
[`ToolCategory`][django_ag_ui.ToolCategory], and the optional `confirm` (a
human-readable confirmation prompt) and `summary` (a tool-call card label)
strings. The [`@tool`][django_ag_ui.tool] decorator (and the registry's `add`)
builds the spec and registers it, defaulting the name to the function name and
the description to the first paragraph of its docstring.

At registration the registry derives a JSON Schema from the function signature
and stores it alongside the spec as a [`ToolBinding`][django_ag_ui.ToolBinding],
so tool listings never re-introspect on each request. Tool callables must be
fully typed — an untyped tool breaks schema generation.

The registry can dispatch synchronously (`call`) or asynchronously (`acall`);
`call` refuses coroutine functions rather than silently returning an un-awaited
coroutine.

### Destructive metadata and `x-destructive`

AG-UI has no native concept of a "risky" tool, so
[`build_input_schema`][django_ag_ui.build_input_schema] stamps two JSON-Schema
extensions at the schema root:

- `x-destructive: true` (the key is
  [`X_DESTRUCTIVE_KEY`][django_ag_ui.X_DESTRUCTIVE_KEY]) when `destructive=True`.
- `x-category` (the key is [`X_CATEGORY_KEY`][django_ag_ui.X_CATEGORY_KEY])
  carrying the tool's [`ToolCategory`][django_ag_ui.ToolCategory] value.
- `x-confirm` (the key is [`X_CONFIRM_KEY`][django_ag_ui.X_CONFIRM_KEY])
  carrying the `confirm=` confirmation prompt, when set.
- `x-summary` (the key is [`X_SUMMARY_KEY`][django_ag_ui.X_SUMMARY_KEY])
  carrying the `summary=` tool-call card label, when set.

AG-UI passes these extensions through verbatim. A client (such as the
`@artooi/agents-web-components`) reads `x-destructive` and gates execution behind
an inline confirmation card (showing `x-confirm` as the prompt and `x-summary`
as the card label). **The wire stays vanilla AG-UI** — this gating is purely
client-side and applies only to **client-registered** tools. Server-side tools
(this package's `@tool` registry and MCP-bridged tools) run mid-stream and
are **not** gated: `x-destructive` reaches the LLM as a schema hint, but no
server-side confirmation happens today. A real server-side gate is planned (a
`ToolGuard` + typed `ask_user` mechanism).
[`DEFAULT_SYSTEM_PROMPT`][django_ag_ui.DEFAULT_SYSTEM_PROMPT] steers the model to
call destructive tools directly (with the right arguments) and let the client
gate them, rather than refusing or asking for confirmation in-band.

`build_input_schema` handles the primitive parameter types — `str`, `int`,
`float`, `bool`, `list[T]`, `dict[str, Any]`, and `X | None` unions; richer
types fall back to an empty (but wire-valid) schema fragment.

## Building the agent: `AgentConfig` and `build_agent`

[`build_agent`][django_ag_ui.build_agent] turns a registry plus an
[`AgentConfig`][django_ag_ui.AgentConfig] into a Pydantic-AI `Agent`.
`AgentConfig` is a frozen record bundling the resolved `model`, `instructions`,
`audit_logger`, `model_settings`, `retries`, and the already-resolved `toolsets`
/ `capabilities` — so the call site passes one record instead of a long keyword
list.

Each registry tool is registered as a plain Pydantic-AI tool. When an
`audit_logger` is set, `build_agent` composes an
[`AuditCapability`][django_ag_ui.AuditCapability] — a Pydantic-AI capability on
the `wrap_tool_execute` lifecycle hook — that times and records **every** tool
the agent runs: registry tools and composed toolsets (MCP / spec /
attachment / skill tools) alike. Frontend tools declared in the request are
merged by the adapter and are not registered here.

For total control over construction, set
[`agent_factory=`](configuration.md#agent_factory) to a callable matching
[`AgentFactoryFn`][django_ag_ui.AgentFactoryFn]; it replaces `build_agent`
entirely.

## The audit boundary: the `AuditLogger` protocol

[`AuditLogger`][django_ag_ui.AuditLogger] is a runtime-checkable Protocol with a
single method, `record(event: AuditEvent)`. Each
[`AuditEvent`][django_ag_ui.AuditEvent] is a frozen record of one tool
invocation: tool name, a string-ified arguments repr, duration in milliseconds,
a success flag, and either an error string or a result size — plus optional
request/tenancy context (`ip_address`, filled by the view from the driving
request; `organization_id` / `target_type` / `target_id` for custom sinks that
know their tenancy and domain objects).

Recording is **non-raising**: a sink that throws is caught by the
[`AuditCapability`][django_ag_ui.AuditCapability] and logged to the
`django_ag_ui.audit` Python logger, so a broken audit backend degrades to lost
audit records, never a broken agent run.

Two implementations ship:

- [`NullAuditLogger`][django_ag_ui.NullAuditLogger] — discards every event. The
  default.
- [`LoggingAuditLogger`][django_ag_ui.LoggingAuditLogger] — writes to the Python
  `logging` framework (`INFO` on success, `WARNING` on failure).

Projects supply their own (Sentry, Honeycomb, custom) by passing
[`audit_logger=`](configuration.md#audit_logger) an instance — so a logger that
needs constructor arguments just works.

### Whom a record names

`user_id` names the user: the primary key as text, and `None` for no user or an anonymous one. On a
run it is the user of the run's `deps`. A run may also act as more than that user. Two more fields
say so, on each tool call and on the [`agent.run` record](#cancelling-a-run) of a run that was cut
off or failed:

| Field | Set for | Value |
| --- | --- | --- |
| `impersonated` | a run whose deps have an `Impersonating` principal, from your `deps_factory=` | the person whose access was used, such as `("user", "42")`; `user_id` stays the actor |
| `chain` | a run of a [named agent](detached-runs.md#work-a-named-agent-does) | the agent, then whom it works for, such as `(("agent", "triage"), ("user", "7"))` |

Both are `None` for a run that acts as its user alone. A named agent's run that ends before its chain
was looked up, as when the agent has been disabled, has no `chain`: nothing had acted as the agent
yet. django-spec-agents documents
[impersonated runs](https://artui.github.io/django-spec-agents/impersonation/).

### Records that are not a run's tool call

`clearance` says what let a tool call run, and is `None` on a record that is no tool call. These are
the records django-ag-ui writes itself:

| `tool_name` | `user_id` | `clearance` |
| --- | --- | --- |
| `agent.run` | the user of the run's `deps` | `None` |
| [`answers.shared_run`](answers.md#accounting) | the identity the shared run acts as: the `shared_user=` account, or `None` without one. Who asked is `reader` in `arguments_repr` | `None` |
| [`mcp_apps.tools/call`](mcp-apps.md#authorisation) | `request.user` | `"approved"` |
| `mcp_apps.resources/read` and `mcp_apps` | `request.user` | `None` |

A view's tool call is `"approved"` because the person answers the view's consent card before the
browser posts it, refused calls included. The route cannot see the card: a client of your own that
posts to it has to ask the person itself. A connector's tool called from a view has a second record,
under the tool's own name, with the same `user_id` and `clearance`.

## Streaming: `DjangoAGUIView` and the AGUIAdapter

!!! info "The contract"
    The wire shape is the web component's [run contract](https://artui.github.io/agents-web-components/contract/run/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

[`DjangoAGUIView`][django_ag_ui.DjangoAGUIView] is an async, callable view
instance. On each POST it:

1. Establishes the user, and **fails closed by default** —
   `require_authenticated` is `True`, so anonymous requests get `401` with JSON
   `{"error": "authentication required"}` (pass `require_authenticated=False`
   to serve them deliberately). Establishing *who* is acting is still the
   **host's responsibility**: a `get_user(request)` callable's return value is
   assigned onto `request.user`, so tools, the MCP bridge, and conversation
   ownership act as that user. `get_user` may be **sync or async**; sync hooks
   run off the event loop in Django's sync executor, so the canonical token
   lookup Just Works:

    ```python
    def get_user(request):
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return Token.objects.select_related("user").get(key=token).user
    ```

    Without a hook, the middleware-provided lazy `request.user` is
    materialized in a worker thread before the gate — with Django's
    DB-backed sessions, touching it on the event loop would raise
    `SynchronousOnlyOperation`. The catalog views (`ToolsView` and `SkillsView`) accept the same
    `require_authenticated` / `get_user` pair, so one policy covers the
    agent endpoint and the catalogs it advertises.
2. Parses the request body into a `RunAgentInput` via
   `AGUIAdapter.build_run_input` (returning HTTP 400 with an error count, not
   the raw payload, on a `ValidationError`).
   Then it refuses an id a store cannot hold, before the stream opens: a
   `threadId`, `runId` or resumed run id longer than its column gets a `400`
   with `{"error": ..., "code": "identifier_too_long"}`, the model is not called
   and nothing is written. The check is django-spec-agents'
   `preflight_identifiers`, which asks each store that has a
   `check_identifiers` method (the default stores, and a scoped store over one,
   counting its prefix) and skips one that has none. A custom store without it
   still refuses at its first write, inside the stream, as a `RUN_ERROR` whose
   `code` is `identifier_too_long`. A resume that a store refuses with
   `IdentifierTooLongError` while it reads the source run's thread is the same
   `400`.
   It also refuses a posted tool result whose call no earlier message makes, with
   a `400` naming those calls in `calls`, beside `error` and `thread_id`: nothing
   is claimed, saved, queued or streamed. A resume may send a result without its
   call. One the resumed run is not waiting on is neither shown to the model nor
   saved.
3. Takes **this endpoint's** `Agent` — built once, on the first request, and
   reused by every run thereafter (via the factory or `build_agent`). See
   [One agent, many runs](#one-agent-many-runs).
4. Builds the run's **dependencies** — `AgentDeps(user=request.user)` — and
   passes them to the run. This is pydantic-ai's own seam for request-scoped
   values: tools, toolsets and capabilities read them off `RunContext.deps`
   rather than closing over the request.

    ```python
    @tool(registry)
    def whoami(ctx: RunContext[AgentDeps]) -> str:
        """Report the acting user."""
        return str(ctx.deps.user)
    ```

    It is what makes spec tools act as the right user with nothing passed at
    the call site — `SpecToolset`'s default extractor reads `ctx.deps.user` —
    and it is where a run's AG-UI `state` lands (`deps.state`), since `AgentDeps`
    satisfies pydantic-ai's `StateHandler` protocol. A request served without
    Django's auth middleware has no `user` attribute at all; that is an
    anonymous run (`deps.user is None`), not an error.
5. Wraps the agent in a `pydantic_ai.ui.ag_ui.AGUIAdapter` and streams its
   encoded events as a `StreamingHttpResponse` with `Content-Type:
   text/event-stream`, `Cache-Control: no-cache`, and `X-Accel-Buffering: no`.
   A stream silent for longer than
   [`HEARTBEAT_SECONDS`](configuration.md#heartbeat_seconds) also carries SSE
   comment frames, so a proxy counting idle seconds does not sever a run that is
   still thinking. Comments are ignored by every conformant `EventSource`, so
   nothing downstream sees them as events.

Non-POST methods get `405 Method Not Allowed`.

### `TOOL_CALL_RESULT` carries an outcome

AG-UI's `TOOL_CALL_RESULT` event defines a `content` string and no field saying
how the call went, so a tool that failed reaches a client byte-identical to one
that succeeded — and every client renders both as a completed call. Pydantic-AI
knows the difference (`ToolReturnPart.outcome`) and has nowhere in the event to
put it.

This package adds it to the result event, in two places under the same key:

```json
{"type": "TOOL_CALL_RESULT", "messageId": "…", "toolCallId": "…",
 "content": "that name is already taken", "role": "tool",
 "metadata": {"outcome": "failed"}, "outcome": "failed"}
```

Read `metadata.outcome`. `metadata` is the open slot AG-UI 1.0 declares on
every event and message, and `@ag-ui/client` 1.0 folds a result event's
`metadata` onto the tool message it appends, so the outcome is on the message a
renderer draws. The top-level `outcome` is the same value for clients on
`@ag-ui/client` 0.x, which is what the web component ran up to 0.40.

| Value | What it means |
| --- | --- |
| *absent* | The call succeeded. Every AG-UI server that does not do this omits the field, so absence has to keep meaning success. |
| `"failed"` | The call ran and failed — a bug, a definitive upstream error, or a domain refusal such as a conflict or a missing row. |
| `"denied"` | The call was refused by a person or a guard, and never attempted. This is what a denied [tool approval](tool-approval.md) produces. |
| anything else | Treat as success. `"interrupted"` reaches the wire because the value is forwarded verbatim, but it is not part of the rendering contract, and neither is any value pydantic-ai adds later. The one value withheld is `"retried"` (Pydantic-AI 2.60 and later): a retry is not a failure and carries no outcome, as it carried none before. |

Both are additive rather than a protocol change, and each survives on the
client it is there for. `metadata` is declared, so every 1.0 client keeps it.
The top-level key is not: the 0.x client parsed events with zod `passthrough`
schemas and kept it, while the 1.0 client strips every key a schema does not
declare and logs the removal, which is why the value is written twice rather
than moved. A client that reads either needs no version negotiation, and one
that ignores both sees exactly the stream it would from any other AG-UI
server.

**The stored thread carries it the same way.** With a conversation store
configured, the tool message a thread keeps for the call has the outcome at
`metadata.outcome` and at the top level, beside the `error` and
`encryptedValue` pydantic-ai writes there for itself. That holds however the run
ended — completed, failed, cancelled, or resumed from server-loaded history —
so a client that replays a thread from the thread endpoint, as the web
component does under `data-threads-url`, reads what the stream told it rather
than marking a refused call as done. A thread stored by an earlier release has
no outcome on its tool messages, and is not rewritten.

Only a **server-side** tool has an outcome here: a frontend tool executes in the
browser and its result comes back in the next request, so the browser already
knows how it went. The view marks itself as a
coroutine function so Django awaits it under ASGI; served over WSGI it emits a
one-time `RuntimeWarning` (SSE streaming needs ASGI). Frontend-declared tools in
the request are merged into the catalog by the adapter automatically.

### An assistant message carries its citations

A model that searches or reads documents can say which sources back which part
of its answer (pydantic-ai's `TextPart.citations`). AG-UI has no field for
them, so this package puts them on `TEXT_MESSAGE_END`, in `metadata`, which
`@ag-ui/client` 1.0 folds onto the assistant message it closes:

```json
{"type": "TEXT_MESSAGE_END", "messageId": "…",
 "metadata": {"citations": [
   {"sources": [{"kind": "web", "url": "https://example.com/sky", "title": "Sky",
                 "excerpts": []}],
    "anchor": {"kind": "content", "start": 7, "end": 11}}]}}
```

Each entry is pydantic-ai's `Citation` in its JSON form:

| Key | What it holds |
| --- | --- |
| `sources` | One or more of `{"kind": "web", "url", "title", "excerpts"}` and `{"kind": "document", "document_id", "title", "excerpts"}`. `excerpts` is a list of passages from the source, possibly empty. It can hold text from your own documents. |
| `anchor` | `{"kind": "content", "start", "end"}` for the text the sources support, `{"kind": "marker", "start", "end"}` for a marker the model wrote such as `[1]`, or `null` when the provider gave no position. |

`start` and `end` count **UTF-16 code units** into the message's whole
`content`, as JavaScript strings do, so `content.slice(start, end)` is the
range. pydantic-ai counts within one text part: parts that stream as one
message are offset by the text before them. A message with no citations has no
`citations` key.

**The stored thread carries them the same way**, at `metadata.citations` on the
stored assistant message, indexing the stored `content`. The two copies split
alike: text on both sides of a file part streams as two messages and is stored
as the same two, so each stored copy's offsets index the text it streamed. A
posted-back message keeps its citations in the next save. Loading history does
not restore them, so the model never sees them.

### An assistant message names the model that gave it

`TEXT_MESSAGE_END` also carries `metadata.model_id`: pydantic-ai's
`ModelResponse.model_id`, the id the model was configured by, such as
`"openai:gpt-5"`, not the dated name the provider reports. When a
`ModelFallback` capability (or django-spec-agents' `build_model_fallback`) moves
a request to another model, the answer names the fallback model, and each
response of a run names its own:

```json
{"type": "TEXT_MESSAGE_END", "messageId": "…",
 "metadata": {"model_id": "anthropic:claude-sonnet-5-6", "model_fallback": true}}
```

`model_fallback: true` is there only when a model other than the request's first
one answered, which is normally the agent's own model; a normal answer carries
`model_id` alone. Every message a split turn streams carries both keys.

The stored assistant message carries the same keys in its `metadata`, and a
posted-back message keeps them in the next save. The fallback mark is also kept
on pydantic-ai's `ModelResponse.metadata`, so replayed server-held history keeps it. The key is absent when
pydantic-ai reports no id (history stored before it recorded one) and on an
assistant message that holds only tool calls, which streams no text end.

[`AGUIServer`][django_ag_ui.AGUIServer] builds this view (plus its sub-views)
from the registry and exposes a namespaced [`.urls`][django_ag_ui.AGUIServer.urls]
tuple you mount at any prefix — see [Mounting](#mounting) below.

## One agent, many runs

The endpoint builds its `Agent` **once** and reuses it for every run. Building
per request meant re-deriving a JSON Schema for each registered tool on every
call — the most expensive thing the endpoint did, repeated to produce a
byte-identical result.

What made the rebuild look unavoidable was that the agent used to carry
request-shaped things. It no longer does; they ride the **run** instead, through
pydantic-ai's own per-run parameters:

| Rides the run | Why it can't sit on the agent |
| --- | --- |
| The MCP toolset | Closes over the request so the agent acts as the logged-in user |
| The `read_attachment` toolset | Closes over the request so the model reads only that user's files |
| The `StepPersistence` capability | Keyed on *this* run's id |
| `AgentDeps` (acting user, client IP) | Per-run by definition |
| `model` / `instructions` | The two hooks below |

So what stays on the agent is exactly what the constructor fixed: the registry
tools, this endpoint's `toolsets` / `capabilities`, the spec capability, model
settings, retries, the tool guard, and the audit logger. None of it can differ
between two requests to the same endpoint, which is what makes the reuse
provable rather than merely plausible. Two endpoints are two `AGUIServer`s, two
views and two agents — the agent is instance state, never module state.

### Varying the agent per request

Two narrow hooks, each `(request) -> value`:

```python
AGUIServer(
    registry,
    model_for_request=lambda request: request.tenant.model,
    instructions_for_request=lambda request: request.tenant.system_prompt,
)
```

`model_for_request` replaces this run's model — a string goes through the same
[`API_KEY`](configuration.md#api_key) / [`provider=`](configuration.md#provider)
resolution the configured model does. `instructions_for_request` replaces this
run's instructions.

**They are narrow on purpose, and the reason is the reuse rather than
ergonomics.** A hook handed the whole request could vary the agent on anything
it read off one, and that is not a set anyone can enumerate — so an agent
reused behind it is either impossible to justify or wrong for the second tenant,
and the second failure is silent. Two named axes can be reasoned about, and both
ride the run rather than the agent.

They also sidestep the [`agent_factory=`](configuration.md#agent_factory) cliff:
supplying a factory turns off the MCP bridge, the spec capability, step
persistence, the attachment toolset, `MODEL_SETTINGS`, `RETRIES`, `toolsets` and
`capabilities` in one go. Varying the model per tenant should not cost all of
that.

!!! note "Instructions are deliberately absent from the agent"
    Even though the endpoint has a resolved default, the agent is built with
    none and the instructions are supplied per run. Pydantic-AI treats per-run
    instructions as *additional* to the agent's — which is exactly a replacement
    when the agent carries none. Baking them in would have made
    `instructions_for_request` either impossible or a cache key, and a key a
    project can vary per user is a key that never hits.

## Mounting

[`AGUIServer`][django_ag_ui.AGUIServer] is the package's front door — one
instance-configured object holding the registry, stores, and auth policy, mounted
the `django.contrib.admin` `site.urls` way. Construct it **once** and `include()`
its [`.urls`][django_ag_ui.AGUIServer.urls]:

```python
from django.urls import path

from django_ag_ui import AGUIServer

agent = AGUIServer(registry, csrf_exempt=False)

urlpatterns = [
    path("agent/", agent.urls),
]
```

- **The registry is passed once.** The object builds the agent view *and* the
  tool catalog from it — no `tools=registry` echo.
- **You choose the mount point** the Django way (`path("<prefix>", agent.urls)`);
  there is no `prefix=` argument.
- **`.urls` is namespaced.** It returns the `(patterns, app_name, namespace)`
  triple `path()` mounts directly (like `admin.site.urls` — no `include()`), so
  the endpoints reverse as `reverse("ag_ui:endpoint")`,
  `"ag_ui:tools"`, `"ag_ui:skills"`, `"ag_ui:threads"`, `"ag_ui:thread"`,
  `"ag_ui:attachments"`, `"ag_ui:attachment"`, `"ag_ui:transcribe"`. Two mounts
  don't collide; override the namespace with `namespace="…"`.
- **Sub-views mount when their backend is active.** The agent endpoint and its
  tool catalog always mount; `skills` mounts when a `SkillRegistry` is passed;
  `threads` / `attachments` / `transcribe` mount when their store/backend
  (resolved from settings by default, or passed explicitly) is not the `Null`
  one. A bare `AGUIServer(registry)` mounts only `endpoint` + `tools`.
- **One auth policy covers the whole mount, closed by default.**
  `require_authenticated` / `get_user` / `authorize` forward to every view the
  object builds, and `require_authenticated` is `True` — a bare mount serves
  nobody who is not logged in.

Because the object holds its own registry and config, you can mount several with
independent registries — one per surface — each namespaced separately.

## Skills

!!! info "The contract"
    The wire shape is the web component's [skills contract](https://artui.github.io/agents-web-components/contract/skills/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

A [`SkillRegistry`][django_ag_ui.SkillRegistry] is an instance (like the tool
registry) holding a catalog of **skills**: pre-defined prompts the client
surfaces as chips and/or a `/`-command palette. Skills are **data, not
callables** — there is no `@skill` decorator; you register them imperatively:

```python
from django_ag_ui import SkillRegistry

skills = SkillRegistry()
skills.add(
    "summarise",
    title="Summarise",
    prompt="Summarise the {selection} for me.",
    description="Condense the current selection.",
    chip=True,
)
```

Each entry is a frozen [`SkillSpec`][django_ag_ui.SkillSpec]
(`name`, `title`, `prompt`, optional `description`, `send_immediately`, `chip`).
`add(...)` is the convenience constructor; `register(SkillSpec(...))` takes a
pre-built spec. The `prompt` is a static string that may contain
`{placeholder}`s the client fills from its skill context before sending.
`send_immediately=True` sends the prompt on pick instead of pre-filling the
input; `chip=True` also surfaces the skill as a chip (the palette lists all
skills regardless).

[`SkillRegistry.payload()`][django_ag_ui.SkillRegistry] returns the
client catalog as a list of camelCase dicts (`name`, `title`, `prompt`, and the
optional `description`, `sendImmediately`, `chip` keys, omitted when at their
default). It is served by `SkillsView`
(`django_ag_ui.skills.skills_view.SkillsView`) — a GET-only callable view — which
[`AGUIServer`][django_ag_ui.AGUIServer] mounts at `<prefix>skills/` (named
`skills`) when you pass `skills=`:

```python
urlpatterns = [
    path("agent/", AGUIServer(registry, skills=skills).urls),
]
```

The web component fetches this endpoint via its `data-skills-url` attribute.

## Tool metadata catalog

!!! info "The contract"
    The wire shape is the web component's [tools contract](https://artui.github.io/agents-web-components/contract/tools/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

Server-side tools — the `@tool` registry and (when
[`mcp_server=`](configuration.md#mcp_server) is set) the MCP server's tools —
execute **server-side**, so their JSON Schema never reaches the browser. A client
therefore can't read an `x-summary` off the schema to label a tool-call card.
The **tool catalog** is the channel for those labels: a small read-only JSON
endpoint the web component fetches via its `data-tools-url` attribute and uses to
map a tool name → a friendly card label.

[`build_tool_catalog(registry)`](api.md#django_spec_agents.agent.build_tool_catalog.build_tool_catalog)
builds the catalog the tools contract defines, a list of entries, and fills each one's
fields as follows:

- `summary` is **always present**, resolved from a fallback chain:
  registry tools use `@tool(summary=…)`
  ([`ToolSpec.summary`][django_ag_ui.ToolSpec]) → a prettified tool name
  (`query_model` → `"Query model"`); an MCP server's tools use `display_name` → `title`
  → a prettified name; a service spec's use a prettified name.
- `summary_template` is a registry tool's `@tool(summary_template=…)`, present only
  when set: a label filled from the call's own arguments, such as
  `"Search orders for {query}"`. A client fills each `{name}` from the top-level
  argument of that name and falls back to `summary` when it cannot. Every placeholder
  must name a parameter of the tool, or registering it raises `ValueError`.
- `description` (a longer blurb, e.g. for a tooltip) is included only when
  available — `ToolSpec.description` for registry tools, the MCP binding's
  `display_description` → `description`, or a service spec's docstring.
- `arguments` says how to show each argument, and is present only when some argument
  has something to say. It maps an argument's name to a node, which may carry:
    - `title`, its own label (one that only prettifies its name is left out);
    - `format`, such as `date` or `date-time`;
    - `oneOf: [{"const", "title"?}]`, the choices with their labels (a Django
      `TextChoices` label, translated in the language active for the request; left out
      when every title only repeats its value);
    - `x-hidden: true`, from `Field(json_schema_extra={"x-hidden": True})`, for a
      readable view to leave out;
    - `properties`, an object's fields by name, each a node of the same kind;
    - `items`, the node for a list's elements.

  `properties` and `items` come from django-spec-agents 0.54.0; an earlier release
  describes nothing inside an argument. A field or element with nothing to say is left
  out. Fields are read to three levels, the arguments being the first and a list staying
  at its own level, and lists nested in lists are followed three deep.

  A registry tool's come from its input schema, where a model's fields appear only under
  `SchemaStrategy.PYDANTIC`: the default, `HAND_BUILT`, leaves a model undescribed. An
  MCP server's tool and a service spec's come from the kernel's caller schema, which
  states formats and choice labels but never a title or a hidden flag.

```json
[
  {
    "name": "search_orders",
    "summary": "Search orders",
    "summary_template": "Search orders for {query}",
    "description": "Search the order book.",
    "arguments": {
      "query": {"title": "Search text"},
      "status": {"oneOf": [{"const": "open", "title": "Open for orders"},
                           {"const": "shipped", "title": "Shipped"}]},
      "since": {"format": "date"},
      "cursor": {"x-hidden": true}
    }
  }
]
```

Registry tools win on name collisions. The `display_name` /
`display_description` are the MCP server's **binding metadata** (consumer-only, never on
the MCP wire), so the catalog surfaces friendly labels for those tools too.

**The MCP server's tools are the ones its own listing shows the caller.** The view
asks the server for the user the request was authorized as: the one your `get_user`
hook returned, else `request.user`, else an `AnonymousUser` for a visitor who is not
logged in. A tool the server's `tool_gate` or listing permissions hide from that
caller is left out, and one they may see is kept, so the catalog never names a tool
the caller cannot use. A server with no gate lists the same tools for everyone. The
registry's tools are the same for every caller.

**With [`routine_authoring=True`](routines.md#let-the-agent-write-routines) the catalog ends with
the four routine tools.** The `arguments` of `create_routine` and `update_routine` name each
weekday, in the language of the request. A name the catalog already has keeps its entry.

`ToolsView` (`django_ag_ui.ToolsView`) — a GET-only callable view holding the
same [`ToolRegistry`][django_ag_ui.ToolRegistry] the agent uses — serves the
catalog for the caller who asks. [`AGUIServer`][django_ag_ui.AGUIServer] builds it from the registry you
pass and mounts it at `<prefix>tools/` (named `tools`) automatically — no extra
argument:

```python
urlpatterns = [
    path("agent/", AGUIServer(registry).urls),
]
```

## Conversation persistence

By default the server is **stateless**: the conversation lives in the message
history the client posts on every turn. Persistence is opt-in via
[`conversation_store=`](configuration.md#conversation_store) and modelled as a
pluggable Protocol, exactly like the audit logger.

[`ConversationStore`][django_ag_ui.ConversationStore] is a runtime-checkable
Protocol with async `load` / `save` / `delete`, plus `list` and `rename` for the
thread drawer (see [Thread history](#thread-history) below), each taking the
`request`. A [`Conversation`][django_ag_ui.Conversation] is a frozen record of a
`thread_id`, the AG-UI `Message` list (the wire shape, round-tripped verbatim),
and an `owner_id` for authorization scoping.

The implementations:

- [`NullConversationStore`][django_ag_ui.NullConversationStore] — the default.
  `load` returns `None`; `save`/`delete` are no-ops. The view treats this store
  as "persistence off" and adds no overhead — it skips wiring an `on_complete`
  callback entirely.
- [`DjangoSessionConversationStore`][django_ag_ui.DjangoSessionConversationStore]
  — stores conversations in the Django session, namespaced by `thread_id` within
  the logged-in user's session (no migration). It does not keep a chat's threads:
  a run saves after Django has saved the session
  ([why, and the check that warns](configuration.md#the-session-store-does-not-keep-a-chats-threads)).
- [`ModelConversationStore`][django_ag_ui.ModelConversationStore] — an abstract
  base for model-backed (or any synchronous) store. It provides the async
  wrapping (`sync_to_async`) and per-request owner scoping; a subclass
  implements the synchronous row operations (`_fetch`, `_store`, `_remove`, and
  the opt-in `_list` / `_rename`, which default to `[]` / no-op) against its own
  Django model. The package ships **no** concrete model on purpose, so it forces
  no migration — you define the model, its fields, and the owner relationship.
  For a ready-made one, see the [reference store](#a-ready-made-durable-store).

When a non-null store is configured, the view persists the run's full message
history when the run finishes streaming, scoped to the authenticated user
(`owner_id`). A thread deleted while its run goes on stays deleted if the store has
[`save_existing`](https://artui.github.io/django-spec-agents/storage/#saving-a-thread-only-if-nobody-changed-it), as
`DefaultConversationStore` and a `ScopedConversationStore` over one do. With any other store, the run's save makes it
anew. A run calls `save_existing` and not `save` for a thread that is stored. A subclass of `DefaultConversationStore` that
overrides `save` alone has no `save_existing`, so your `save` sees every save, and a thread deleted during a run comes back:
override both to keep it deleted.

**A message a run streams is stored under the id the stream announced.** An
answer is stored under the `messageId` of its `TEXT_MESSAGE_START`, a response
that only called tools under the `parentMessageId` its `TOOL_CALL_START`s named,
a tool result under the `messageId` of its `TOOL_CALL_RESULT`, and forwarded
reasoning under the `messageId` of its `REASONING_START`, so anything a client
keys by message id still finds its message after the thread is reloaded, and a
later turn that posts those ids back stores the same message under the same id.
That holds whichever way the run ends: completed, failed or cancelled. An
activity a completed run stores, such as pydantic-ai's `pydantic_ai_compaction`,
is stored under the `messageId` of its `ACTIVITY_SNAPSHOT`, which is the id the
client materialised it under. Of the activities it streamed itself, a failed or cancelled
run stores the views and files it showed and the [messages its tools
enqueued](#conversation-persistence), and no others. It does not store its reasoning.

**A stored message never carries another message's id.** Where the server cannot
tell for certain which streamed message a stored one is, it gives the stored one
a fresh id instead: reasoning withheld by `FORWARD_REASONING`, which was never
announced, and the rare run whose stored copy splits or joins messages
differently from the stream -- text, thinking and then tool calls in one
response. An id the client
keys something by is then lost for that message rather than lent to its
neighbour, so a rating never lands on the wrong answer.
The check covers the run as a whole, since the stream marks no boundary between
one model response and the next: when it fails for one answer, every text-only
answer of that run keeps a fresh id. Activities are checked the same way, per
activity type and by content, leaving aside the `canonical_system` a stored
compaction carries and its `ACTIVITY_SNAPSHOT` cannot; an activity an
`ACTIVITY_DELTA` changed leaves every activity of its type with a fresh id: the
server does not apply the patch, so it cannot tell which stored activity holds
what the client ended with.

Text on both sides of a file part streams as two messages and is stored as the
same two, under their streamed ids. A thread stored before 0.91.1 holds such an
answer as one message, the two texts joined by a newline; a run resumed from
server-held history keeps that message, and its id, as stored.

The earlier turns a [resumed or forked run](step-persistence.md) is seeded with
are stored from the step store's snapshot, where nothing an earlier run
generated carries an id of its own, and neither does a tool result the client
posted ahead of another: pydantic-ai keeps only the last id of the messages it
folds into one. So when a conversation store is configured, the run reads the
source thread's stored conversation and gives each earlier message the id that
row holds for the same message: a tool result by its call, a response that
called tools by its calls, an answer or reasoning by its text, walked in order
so a repeated "ok" takes the id of the matching "ok" and not an earlier one. A history that was
compacted has lost its start, so its last run is looked for from the end instead: see
[which run a resume continues](#which-run-a-resume-continues).
An activity is paired by position within its type instead: the row must hold at
least as many activities of the type as the earlier turns do, the first of them
pair with the earlier turns' activities in order, and only when every pair holds
the same content does each take its pair's id. The stored row and the earlier
turns both carry a compaction's `canonical_system`, so the contents are compared
as they are. When the row holds fewer, or any pair differs -- a failed earlier
run's compaction, which the row does not hold, is the usual cause -- every
activity of that type is stored under a fresh id, never another activity's.
The same never-lend rule holds: a message the row does not hold -- the row was
deleted, overwritten, or describes a different conversation -- is stored under
a fresh id, unless the [run's log](#which-run-a-resume-continues) gives the one it
streamed under. Without a conversation store there is no row to read and nothing is
saved, so there are no stored ids to keep.

**A message a tool enqueued is stored as the activity it streamed as.** A tool
that calls `RunContext.enqueue` hands the model a message mid-run, and
pydantic-ai streams each delivery as an `ACTIVITY_SNAPSHOT` of type
[`ENQUEUED_MESSAGES_ACTIVITY_TYPE`][django_ag_ui.constants.ENQUEUED_MESSAGES_ACTIVITY_TYPE]
(`pydantic_ai_enqueued_messages`), under the id `enqueue` returned and with the
delivered messages as its `content`. Those entries carry the same metadata as
ordinary messages, such as the model that gave an answer, its citations or a
failed tool call's outcome. A run stores it as that activity, under
that id, however the run ended, not as a user message, so a reloaded thread shows it as it was shown
live and never posts the tool's words back as the user's. A delivery the run's
history does not hold whole, in stream order, leaves every delivery of the run as
the history has it, unless the run failed, was cancelled, or had a [compaction](compaction.md)
that removed or moved it: such a run stores each delivery as it streamed, where it streamed. And a message removed with `dequeue` never streams and is never stored.
`@ag-ui/client` leaves activities out of what it posts, so the model sees a
delivery in the run it arrived in, and a client that does post one has it
loaded once as the delivered messages.

**An enqueued system prompt is neither streamed nor stored in `'server'` mode.**
With `MANAGE_SYSTEM_PROMPT` `'server'`, the default, a `SystemPromptPart` a tool
enqueues reaches the model and not the client: it is in neither the event stream,
the saved thread nor what `threads/<id>/` returns, and the rest of its delivery is
stored as the streamed activity. The stored copy of a run's messages, and of the
history it resumes, leaves out every system prompt, while the model's history
keeps them, so a resume from a step snapshot still hands them to the model. With
`'client'`, the stream and the thread both carry an enqueued system prompt.

**A resumed run does not store the compaction summary it hands the model.** A
[compaction strategy](compaction.md) writes a summary, or a note of what it left out,
into the history a run is resumed from. It is written for the model and can repeat a
system prompt, so the saved thread leaves it out under either `MANAGE_SYSTEM_PROMPT`,
while the model still receives it on that resume. The turns the summary replaced stay in
the thread, [up to the end of the resumed run](#which-run-a-resume-continues). The new turn follows, and the
next ordinary turn sends the model the stored turns.

**A message a tool enqueued in a run that was not saved is stored from what the mount kept of it**, as when the
run's worker was killed:

- **With a `run_store=` and a signed-in user, it is stored as the activity it streamed as**, whole, in its
  place and once, as the [run's log](detached-runs.md) holds it. That is so where a compaction
  removed it, and where the run was killed before the model answered it. A file that a tool enqueued as
  bytes is left out, as when a run saves itself. The model is not sent a message its
  history lacks. Where a prompt sent again [cuts the thread](#which-run-a-resume-continues) at the
  run or before it, the message goes with the run's other steps. It can be lost where the client went on by
  posting the whole thread, which leaves such messages out, instead of resuming the run.
- **With only a `step_store=`, for an anonymous caller, or once the log is pruned, it is not stored** in
  those two cases. Any other is stored as that activity, with what a compaction kept of it.
  A `StepPersistence(capture_frontier=True)` of your own also snapshots a request before what
  it delivers is marked, so with one, a tool's message that the model had not answered can be stored as the user's.

One from a saved run that failed or was cancelled on its tool's result is in the thread at once, on any mount, and goes to the
model with the next prompt. Before 0.137.0 such a run was saved without it, and a thread that a resume then stored so does not get
it back.

The step snapshots of a run say which messages its tools enqueued, in the messages' metadata, which no
provider is sent. The snapshots of a run made before 0.126.0 do not, so without the run's log, a resume of
an unsaved one still stores such a message as the user's. A thread that already holds one as the user's is not changed.

**A resume that answers a call keeps the call, and the model reads the answer.** A run that ends waiting
for a tool the browser runs, or for an approval, is resumed from the call it ended on: the model gets the
call and its result, and an approved call runs. The stored thread stays as it was up to the call and what the
run stored beside it, such as a message a tool enqueued, and the answer follows. A resume or a fork that
answers nothing continues from before the call.

A stored prompt posted again before the answer keeps its place, with the call after it, and takes the new
text if it was edited. One posted after the answer is asked again: the thread is cut at it, and the answer
is not stored, since its call is gone.

A later resume of the run that answered keeps the two together, also after another branch was stored over the
thread: where the thread keeps a prompt posted with the answer but lost the call, the call comes back before
the answer, with the prompt that led to it. Where the resumed run's history has lost the call too, as when an
edit of an earlier prompt cut it, the result is dropped.

The call and its arguments come from the step store, where the server records what a run was left
waiting on. A [parked run](detached-runs.md#a-run-that-parks) is answered through its run store. For any
other run:

- **An approval runs only the call that run held for approval, with the arguments it was held with.** One
  for any other call, from another thread than the run's own, or with `editedArgs`, runs nothing and
  ends in `RUN_ERROR`, or in a `404` where the run has no settled step. That holds for a
  first approval and for one of a call that asked again. To let a person edit the arguments, post the
  [whole thread](tool-approval.md#custom-clients) instead, or give the mount a `run_store=`.
- **A result counts for any open call that is not held for approval.** One for a call held for approval does
  not reach the model.
- **Answer every call of the turn in one post.** An approval that leaves another call open runs nothing and
  ends in `RUN_ERROR`. A browser's result alone goes on, and the model is told the held call was interrupted.
- **A resumed approval counts once.** One resumed again after the call ran, failed or was denied gets a
  `404` that names the call, and of two at the same moment one runs it. An approval whose run ended before
  the call started can be given again. This takes a step store that [hands an approval to one
  run](tool-approval.md#one-approval-runs-a-call-once), as `DefaultStepStore` does.
- **A tool that raises `ApprovalRequired` again once approved is approved again by another resume**, of the
  run that asked again. If an approval posted with the whole thread edited the arguments, the call runs
  with the edited ones. A run that failed or was cut off after the approval holds no call, so approving
  it by a resume runs nothing.

A run that ended before 0.125.0 has no such record. Unless it parked, answer its browser calls, or deny
a held one, by posting the whole thread in place of a resume. A call it held for approval can no longer
be approved: the approval gets a `404`, and the person has to ask again. An approval posted with the
whole thread is compared with the same record, [on the mounts that keep
one](tool-approval.md#which-approvals-are-checked).

### Which run a resume continues

**A resume stores the thread as the resumed run left it, then the new turn**, whether or not a compaction shortened
the history the model reads:

- **What the run held stays**: every prompt with its files and `metadata`, every answer and every step up to the end of
  that run, each once and under its own id.
- **A turn that only another branch holds leaves the thread**, a prompt that got no answer included. It comes back when
  a run of that branch is resumed.
- **A prompt that is sent again cuts the thread there**, and what followed it goes. If it was edited, its old text and
  its old answer go too. One that is unchanged and has a new prompt after it cuts nothing.
- **What your code changed in the stored thread stays**, a prompt or an answer that it added, reworded or took out.
- **The model reads what your code left of a prompt or an answer**, not the text it deleted or reworded. A prompt that
  your code added is stored and shown, and is not sent to the model.

The model goes on from its own history, with those changes made in it. Where that history holds a summary that may tell
of the old text, the model reads the stored thread instead, in full, and the run may compact it again. A tool call
that your code took out can stay in what the model reads, with its result. Save the thread with every
message that your store returned, the ones no client is sent included: one of them records what the last run stored,
and a change is found by that record. So a change is not seen in a thread that was last saved before 0.143.0.

**A run that resumes nothing adds a new prompt that is posted alone to the thread.** The earlier turns stay, then come the
prompt and its answer. The model reads only what was posted. The client can go on with posts of the turns since that
prompt, and the earlier ones stay then too. To start afresh, use a new thread id.

A post that holds turns of the thread from before that prompt stands for the whole thread, and replaces it, as in a thread
without such a prompt. So does a stored prompt that is sent again alone, edited or not: the turns before it leave the
thread. If it was posted alone before, only its own turn and what followed it are replaced. A thread that
your code saved without the record of the last run does not say where such a prompt began, so there a post of the turns
since it replaces the thread.

**With a `step_store=`, the thread is saved as a run sends its first request to the model, with the new turn, and again as
the run ends.** The turns that an edit or another branch replaces leave the stored thread at that request, also if the run
is then killed. So a run killed while it waits for its first reply keeps its prompt: a resume of it goes on from there, with
or without a `run_store=`. That takes one more step snapshot a run. A run that is killed before its first request leaves
nothing to resume and the thread as it was. So does one killed before its first step that resumed nothing and was sent
only a later stored prompt again. A run whose first save fails goes on, and the failure is logged.

**A run that was killed before it ended is resumed the same way.** Its steps are then read from the [run's
log](detached-runs.md#what-a-runs-log-keeps), which takes a `run_store=` and a signed-in user, and an answer that was cut
off partway stays as far as it had streamed. The model does not read that part. A call that got no result is not
stored, unless the new post answers it. Until the thread is next saved, `threads/` lists those steps too.

**Without the log, less of a killed run is kept.** That is so with only a `step_store=`, for an anonymous caller, and
once the log is pruned. Its steps are read from its step snapshots, which do not hold an answer that was cut off. Where
another branch was saved over the thread since, or the run's start was not saved, the thread is worked out from the
history that the model reads. After a compaction it can then lack a prompt or a call that was removed there, or show an
edited prompt with its old text.

A file the client sent as bytes to a run, killed or saved, is lost where another branch was saved over the thread and a
compaction had removed the prompt before the run took a snapshot. The prompt is stored without the file, and one that was only
such a file is not stored. A linked file stays, and so does every file sent to a [queued](detached-runs.md) run.

**Each step snapshot lists the thread's prompts in order**: their ids, digests of their text and files, and
which were sent together. The list takes about 210 bytes for a prompt with one file, once in every snapshot.
Each request also records which prompts it was made of, with the `metadata` they were posted with. A thread where
two prompts share an id gets no list, and neither has a run recorded before 0.134.0. Without a log to read, the
thread of such a run can show another branch's image or edited text, or lose a prompt that was posted ahead of another.

Where a post holds several prompts, they are stored where a run that saves itself stores them. The last one is
asked again: the thread is cut at it, and it goes after a new prompt that was posted ahead of it. A stored
prompt posted ahead of the last one keeps its place and its answer, if its text and its files are the stored
ones. If either was edited, it replaces the stored one and drops what followed it, as when it is sent alone. Only a post that also
answers the call the run waits on keeps the call: the new text is then stored in the old one's place, and what
followed it stays.

The same prompt sent again to a run that was killed drops that run's steps from the thread, edited or not, also after a
compaction.

**The model reads the thread up to the prompt that is sent again, then the new turn.** It reads neither the old text nor
what followed it. That holds for any of several prompts sent in one turn, for one whose run failed before any reply,
and for an edited prompt posted ahead of a new one. An unedited stored prompt posted ahead of a new one cuts nothing, so
the model reads it in its place and again in the new turn.

There are three exceptions. Where the result of the browser tool call that the run waits on is posted after the prompt,
nothing is cut: the model reads the old text, the call and its result, then the new turn. And without a conversation
store there is no stored thread to go back to, so after a compaction the model keeps the summary of the turns before the
prompt, and can still read what followed it. The summary stays too where a call from before the prompt still waits for
an approval, since the call can only be run from the history.

After a [compaction](compaction.md) the history may no longer hold that prompt, or hold a summary, which can tell of
what is cut. The model then reads the turns before the prompt from the stored thread, in full, as if the client had
posted them. The run may compact them again. What only the history held of those turns, such as a file the stored thread
leaves out, is not read again. Neither are messages that call a tool ahead of the thread's first prompt, and their
results, as where the host removed the prompt they answered: a compaction could keep a result without its call.

A run that is sent the thread's first prompt again has no turn ahead of it. If it fails before any reply, a resume of it
goes on from that prompt, as with the first run of a thread.

A prompt sent again alone, with the same text and another image, shows the new image. Resume a run from before that,
whose history still holds the prompt, and the thread shows the image that run was sent, or none if it had none: the one
the model reads there. Resume the run that was sent the new image, and the thread shows that one again. That is so for a
file sent as bytes and for a linked one, and where the text was edited as well. The turns that followed the other image
go with it.

A prompt the thread stores after the resumed run can be posted again too, such as one that got no answer because
the provider failed. A post of the whole thread and a new prompt to an earlier run is accepted, the model reads
both, and they are stored in the order they were posted. If that run was killed before its save, its turn goes
before them.

A stored prompt that the resumed run's history no longer names can be asked again where a step snapshot lists it. For a
run with no such list, as one recorded before 0.134.0, the run ends in `RUN_ERROR` before the model is called. One that
was posted to a run that was killed can still be asked again, until a run saves the thread at its end. A run with no
list is refused too where the thread does not show whether it had the prompt:

- the thread does not hold the resumed run, as when another branch was saved over it, and the run's history was
  compacted;
- the thread holds nothing of the resumed run's history, and the prompt or one after it was answered.

Post the new prompt alone there, or resume a run the thread holds.

### Thread history

!!! info "The contract"
    The wire shape is the web component's [threads contract](https://artui.github.io/agents-web-components/contract/threads/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

The store also powers a **chat-history drawer**: a user's past conversations,
each loadable, renamable, and deletable. Two Protocol methods back it, both
owner-scoped:

- `list(*, request)` returns [`ConversationMeta`][django_ag_ui.ConversationMeta]
  — `thread_id`, `title`, `updated_at`, `preview` — **metadata only**, no message
  bodies, so the drawer stays cheap. `NullConversationStore` returns `[]`;
  `DjangoSessionConversationStore` enumerates the session's own threads (titles
  derived from the first user message; a preview is the latest text the user or
  the assistant wrote, never a tool's data);
  `ModelConversationStore._list` defaults to `[]` until a subclass overrides it.
- `rename(thread_id, title, *, request)` sets a thread's display title. The
  session store persists it (overriding the derived title);
  `ModelConversationStore._rename` is a no-op until overridden.

[`AGUIServer`][django_ag_ui.AGUIServer] mounts [`ThreadsView`][django_ag_ui.ThreadsView]
automatically whenever the conversation store is active (a non-`Null` store,
resolved from [`conversation_store=`](configuration.md#conversation_store) by
default or passed as `conversation_store=`), exposing them over HTTP for the web
component's `data-threads-url`:

| Route | Method | Action |
| --- | --- | --- |
| `<prefix>threads/` | `GET` | list the user's threads (metadata only) |
| `<prefix>threads/<id>/` | `GET` | that thread's messages (server-side rehydration) and `guides_offered` ([Guides](guides.md)) |
| `<prefix>threads/<id>/` | `PATCH` | rename (`{"title": "..."}`) |
| `<prefix>threads/<id>/` | `PATCH` | store why the page started no further run (`{"stopped": {...}, "results": [...]}`; see [A run that met the page's limit](#a-run-that-met-the-pages-limit)) |
| `<prefix>threads/<id>/` | `DELETE` | delete the thread |
| `<prefix>threads/<id>/read/` | `POST` | mark the thread read (with a run store; see [Thread status](detached-runs.md#thread-status)) |
| `<prefix>threads/<id>/children/` | `GET` | the thread's child sessions (with `child_threads=`; see [Delete a parent](detached-runs.md#delete-a-parent)) |

Every operation is scoped to the acting user — a thread owned by someone else
reads as `404`, never another user's history — and the view carries the same
`require_authenticated` / `get_user` auth seam as `DjangoAGUIView`.
A thread id longer than the store's column is not found on the default store, so
`GET` and `PATCH` answer `404` and `DELETE` its usual `204`; a store that refuses
it with `IdentifierTooLongError` gets a `400` naming the field and its limit.

### A run that met the page's limit

A page answers its own tools' calls by starting the next run, and may stop after a number of such rounds. The results of the
last round then reach nobody, as no run carries them. The page can store them, and why it stopped, without a run:

```http
PATCH <prefix>threads/t1/
Content-Type: application/json

{
  "stopped": {"run_id": "r7", "reason": "round-limit", "limit": 10},
  "results": [
    {"id": "m9", "role": "tool", "toolCallId": "call-3", "content": "{\"colour\": \"blue\"}"}
  ]
}
```

| Key | What it is |
| --- | --- |
| `stopped.run_id` | the `runId` of the thread's last run, the one that left the calls open |
| `stopped.reason` | `"round-limit"`, the only one there is |
| `stopped.limit` | optional: the page's limit, a whole number above 0, for its notice |
| `results` | optional: AG-UI tool messages with text `content`, at most one for each call. `error` is kept, and `metadata` is not |

The answer is `200` with `{"thread_id": "t1", "stopped": {...}}`. From then on `GET <prefix>threads/<id>/` has the results
among its `messages`, and the same `stopped` beside them:

```json
{
  "thread_id": "t1",
  "messages": ["..."],
  "guides_offered": [],
  "stopped": {"run_id": "r7", "reason": "round-limit", "limit": 10}
}
```

The key is there only while it holds. The next run that starts on the thread takes it away, whether that run ends well or
fails. So does your own code, if it changes how the thread ends. A thread without the key was stopped by the person, ended by
itself, still has a run, or waits on an approval. The page has to say which runs met its limit: the server cannot see it, nor
that the person pressed Stop.

The next run reads the results as results. A client that posts the thread as it was given it posts them too, and
[`resume/<run_id>/`](#which-run-a-resume-continues) of that run adds them to a post that lacks them, until another run is
saved: after that, post the results yourself. Where the post asks a stored prompt again, they go with the answer it
replaces. The event stream of `threads/<id>/events/` ends with them, less their `error`, which that event has no field
for. Its JSON page does not have them.

The thread of a [detached run](detached-runs.md) waits on the calls that the run left, and `GET <prefix>threads/` lists them
as its `interrupts`. A call whose result is stored this way leaves that list, and with none left the thread is listed as
`idle`. Its last run can still be resumed, once. This takes a run store with `settle_waiting`, which django-spec-agents'
`DefaultRunStore` has from 0.81.0 on. With another one the thread stays listed as `waiting` until its next run, so go by
`stopped` and the `messages` of the thread there. It does too where that write fails, which is logged: the results are stored
all the same, and the same post sent again tries it once more.

| Refused | Answer |
| --- | --- |
| a body that is not of this form, or that has a `title` too | `400 {"error"}` |
| a result for a call that the run did not leave open, or that has another result by now | `400 {"error", "calls", "thread_id"}`, and nothing of the post is stored |
| a thread that does not exist, or is another person's | `404 {"error": "not found"}` |
| `run_id` is not the thread's last run, or that run goes on, failed or timed out, which only a run store tells, and one whose server was killed before it stored the end counts as failed; or your code changed how the thread ends, or took out [the record of the run](configuration.md#what-the-server-records-in-a-stored-thread) | `409 {"error", "thread_id"}` |
| the run waits on an approval or a question, or left no call open | `409 {"error", "thread_id"}` |

The same post sent again answers the same and changes nothing. Await the answer before you send the next run, or that run can save the
thread without the results. A server from before 0.145.0 answers `400`, as for a rename
without a title.

### A ready-made durable store

For cross-device, per-user history without writing your own model, opt into the
`django_spec_agents.contrib.store` app: add `"django_spec_agents.contrib.store"` to
`INSTALLED_APPS`, run `migrate`, and set
[`conversation_store=`](configuration.md#conversation_store) to
`django_spec_agents.contrib.store.default_conversation_store.DefaultConversationStore`.
It ships a `StoredConversation` model and a `ModelConversationStore` subclass with
denormalised `title` / `preview` / `updated_at` columns so the thread list is a
single cheap query. Projects that don't opt in get no model and no migration.

!!! note "Deferred to a later release"
    The plan's server-authoritative **merge-by-id** policy (reconciling stored
    history with the posted messages so the client can only append, not rewrite,
    past turns) is designed but **not yet implemented**; today the store mirrors
    the run's messages on completion and the client remains the source of truth
    for the posted history. (The owner-scoped rehydration endpoint **is** now
    shipped — `GET <prefix>threads/<id>/` above.)

## File uploads

!!! info "The contract"
    The wire shape is the web component's [attachments contract](https://artui.github.io/agents-web-components/contract/attachments/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

A user can attach files to a conversation — drop a PDF or image into the
composer, send a message, and let the agent read it. The design keeps the AG-UI
wire **vanilla**: files upload out-of-band to their own endpoint and travel as
lightweight **refs** (`id` / `name` / `mime` / `size`), never as base64 on the
message stream — the same principle the [tool metadata
catalog](#tool-metadata-catalog) uses to keep schemas off the wire.

The lifecycle:

1. The composer uploads each file (multipart `POST <prefix>attachments/`) and
   gets back an [`AttachmentRef`][django_ag_ui.AttachmentRef] — a durable handle,
   not bytes.
2. The user sends a message carrying the refs, as an array at
   `metadata.attachments` — `metadata` is the open slot AG-UI 1.0 declares on a
   message, so every 1.0 client sends it intact. Web components up to 0.40 send
   the same array as a top-level `attachments` field instead, which AG-UI does
   not declare but `ag_ui.core` keeps (`extra="allow"`), and the server reads it
   whenever `metadata` has no `attachments` key. The server derives a **manifest**
   from the posted messages (see [`RUN_CONTEXT`](configuration.md#run_context))
   and gives it to the model as fenced context, so the model knows a file exists
   and what id reads it.
3. When the model needs a file's contents, it calls the built-in
   `read_attachment(attachment_id)` tool, which resolves the bytes **server-side,
   owner-scoped to the acting user**.

The manifest is derived from the message list rather than from the current
request's uploads, because the client clears its per-run list once a run settles
— so refs stay visible on follow-up turns about the same file. A resume or a
fork may post only its new turn, so there the manifest also reads the stored
thread, as far as the run resumes it. A stored thread
keeps the client's messages as posted, ids and attachment refs included on
either carrier, so the chips (and the ids) survive a page reload.

A resume of an earlier run cuts the later turns from the thread. Resuming or
forking a run of such a turn brings its messages back with their `metadata`,
file refs included, from a copy in the step store's snapshot. The copy is beside
the prompt, in pydantic-ai's `ModelRequest.metadata`, and is never sent to the
model. It has two limits: a run recorded before django-ag-ui 0.113.0 has no copy,
and of several user messages posted in one turn only the last gets its `metadata`
back from a run recorded before its [thread's prompts were
listed](#which-run-a-resume-continues).

### Bytes reach the model, not the row

Step 3 is where the wire's "refs, never bytes" rule meets its one exception: for
a PDF or an image inside the size cap, `read_attachment` returns the file itself,
and the model needs it. That return serialises onto the wire as a synthetic user
message whose whole content is a base64 `document` part — so left alone it lands
in the conversation row, ships back to the browser on every thread load, and is
posted again by the client on every turn after a reload. A 2.6 MB PDF is roughly
3.5 MB of base64 in a single row.

The bytes are therefore taken off the user messages among the run's own new messages
on the way to the store, and off the user messages the server loaded into a resumed
run's snapshot when that is dumped into the row. They still reach the model during
the run, which is the only place they were ever needed. This covers files in user
messages and in the messages a tool queued with `ctx.enqueue`, which are stored
inside an activity, where the same bytes are taken off. A file a host tool returns
as its own value, bare or inside a dict, is the exception: it stays in the tool
result. A file given by URL is a reference, and is kept.

**A resume writes the client's inline files back to the stored thread.** The
snapshot a run is resumed from holds the files the client sent as well as those
the server loaded, sometimes in one message. A run therefore records a digest of
each inline file its client posts, and a later resume or fork stores those files
again, under the message id they came with, in whichever thread it runs in. Every
other inline file in a user message of the snapshot is left out: an attachment
`read_attachment` returned, a file a capability added to the prompt, or one a
queued message carried. So resuming a run whose prompt was a pasted image keeps the
image, even after a resume of an earlier run in the same thread has cut that turn
from the row.

Once the row has lost such a file, a resume cannot bring it back from a run recorded
before 0.109.0, which has no digests. From a later run that was recorded before its
[thread's prompts were listed](#which-run-a-resume-continues), it cannot bring back:

- several prompts sent in one turn, of which only the last keeps its inline
  files, and an earlier one that was only a file is left out of the thread;
- a prompt that resumed a run the model never finished answering, such as one
  that failed after a tool call;
- a prompt to which a capability adds a prompt of its own: the client's image is
  lost;
- an image prompt whose run failed before any reply, when the next turn posts the
  whole thread: the two prompts load as one request, and once a resume of an earlier
  run has cut them from the row, resuming that turn brings the first back with only
  its text, under a new id, or not at all if it was only the image.

With or without files, when a host's capability folds the history into a summary
and the replies are word for word the same, a resume can match the wrong reply
and drop turns from the stored thread.

**What the server does not touch is the history the client posted.** The rule is
that a stored thread never holds bytes the server generated (bar a file a host tool
returns as its own value, which [stays in its tool result](#bytes-reach-the-model-not-the-row),
and a file the model makes with [`PRESERVE_FILE_DATA`](configuration.md#preserve_file_data) on)
and the server never discards bytes the client sent, so an inline image a front end puts in a message reaches both the
model and the row untouched. Stripping the posted history too would have been the
tidier symmetry and the wrong one:
[`ALLOW_UPLOADED_FILES`](configuration.md#allow_uploaded_files) governs provider
file-id references, not inline content, so a `data`-sourced image part reaches
the model whatever that setting says — taking it off the way in would silently
blind the model to any pasted image.

**Rows written before this are cleaned at rest, not by the run loop.** A
conversation stored by an earlier release keeps its base64 until something
rewrites it, and that something is a management command rather than the next run:
with django-spec-agents'
`django_spec_agents.contrib.store` app installed, `manage.py
agent_store_strip_inline_bytes` (`--dry-run` to see what it would reclaim) does
structural JSON surgery on the stored rows, keeping every message id and every
attachment ref intact. It also cleans a file a tool queued before 0.110.0, inside
its activity. It leaves a file kept by
[`PRESERVE_FILE_DATA`](configuration.md#preserve_file_data) alone unless you add
`--include-preserved`. It does not touch the run logs: one keeps a cleaned file's
bytes until it is pruned. The attachments themselves are untouched in the
attachment store, so the model still reaches every file by id.

**What changes for a reader.** A follow-up question about the same file, asked
after a page reload, makes the model call `read_attachment` again instead of
finding the file already in its history. Within one session that was always the
case — the bytes never travelled the event stream, so the client never had them
to post back — and the extra call is server-side, owner-scoped, and cheaper than
the upload it replaces.

**The model is told when a file is gone.** The tool result that described the file stays in the
history without it, so a later run would otherwise read that the contents "were attached". In
its place the model reads "[chart.png] is no longer attached." and how to get the file back:
`read_attachment` with the same id, or the spec tool that returned it, called again. A service
is the exception, since calling it again repeats what it does: there the model is told to say
that it no longer has the file. This holds for any run whose history has lost the file, whether
the client posted that history or the server loaded the stored thread:

| A run that starts from | The model gets |
| --- | --- |
| an approval, an answer to `ask_user` or a new message | the new note |
| a [headless](detached-runs.md) follow-up turn or answer | the new note |
| the snapshot of the run that read the file (`resume/<run_id>/`) | the file, and the note as it was written |

Only what the model is sent changes. The stream, a replay, the stored thread and the snapshot
keep the note the tool wrote. django-spec-agents'
[`DetachedFileNotes`](https://artui.github.io/django-spec-agents/storage/#the-read_attachment-tool)
does this, and an [`agent_factory=`](configuration.md#agent_factory) agent has to add it itself.

### The store

[`AttachmentStore`][django_ag_ui.AttachmentStore] is the persistence seam, set
via [`attachment_store=`](configuration.md#attachment_store). Every method is
async and owner-scoped — one user's id can never resolve another's file, the
security boundary for the feature. The default
[`NullAttachmentStore`][django_ag_ui.NullAttachmentStore] keeps uploads off
(`410 Gone`); subclass the abstract
[`ModelAttachmentStore`][django_ag_ui.ModelAttachmentStore] for your own model,
or opt into the [ready-made durable store](#a-ready-made-durable-store) which
keeps bytes in Django `Storage` (filesystem by default, S3/GCS via `STORAGES`).

### The endpoints

[`AGUIServer`][django_ag_ui.AGUIServer] mounts
[`AttachmentsView`][django_ag_ui.AttachmentsView] automatically whenever the
attachment store is active (a non-`Null` store, resolved from
[`attachment_store=`](configuration.md#attachment_store) by default or passed as
`attachment_store=`):

- `POST   <prefix>attachments/`      — multipart upload under the `file` field;
  validates [size](configuration.md#attachment_max_bytes) and
  [type](configuration.md#attachment_allowed_types) **server-side**, then returns
  `201` with the ref JSON.
- `GET    <prefix>attachments/<id>/` — stream the bytes back (owner-checked), as
  an `attachment` with `X-Content-Type-Options: nosniff` so an uploaded
  `text/html` can't execute as a same-origin page; missing / cross-owner → `404`.
- `DELETE <prefix>attachments/<id>/` — drop the attachment (`204`).

All owner-scoped, and authenticated by default like the catalog views —
which is load-bearing here rather than a parity choice, since an anonymous
caller has no files to reach. The web component reads
`data-attachments-url` to drive the composer's upload tray.

## Client-supplied run context

A `RunAgentInput` carries a `context` list — ordered `{description, value}` pairs
the host page fills in with whatever the user is looking at. Pydantic-AI's
`AGUIAdapter` deliberately leaves that field (like `forwardedProps` and
`parentRunId`) to the consumer, so this package is what delivers it, alongside
the [attachment manifest](#file-uploads) derived from the posted messages.

Both arrive at the model in one **fenced, labelled block** headed
`<untrusted-client-context>`, telling the model in as many words that everything
inside it is data describing the user's situation rather than instructions, and
that the operator's rules win. The marker itself is neutralised wherever a client
value contains it, so the fence cannot be forged or closed early.

The block is delivered as **additional run instructions**, not as a message and
not merged into the operator's prompt string. That placement is what keeps it
out of the record: instructions live on the model request, so the text is never
written into the stored thread and never echoed back to the browser. It is also
re-rendered on every model request, so it survives compaction and stays in front
of the model on the later steps of a long run — which is why it is capped
([`MAX_CHARS`](configuration.md#run_context)), with anything over the ceiling
truncated behind a visible marker.

## Cancelling a run

!!! info "The contract"
    The wire shape is the web component's [thread-runs contract](https://artui.github.io/agents-web-components/contract/thread-runs/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

AG-UI has **no server-side cancel route**. A run is one streaming HTTP request;
the client cancels it by aborting that request, and the server observes a
disconnect. The view handles that disconnect explicitly rather than leaving the
teardown to garbage collection:

- **Provider teardown is guaranteed.** The view keeps a reference to the
  innermost event generator — the one whose context manager owns the model
  provider's streaming request — and closes it when the disconnect surfaces, so
  no orphaned upstream generation keeps running (or billing) after the client
  stopped listening.
- **The partial exchange is persisted.** With a non-null
  [`conversation_store=`](configuration.md#conversation_store) configured, the
  truncated conversation — the client-posted history plus whatever assistant
  text and completed tool calls streamed before the disconnect — is saved with
  the same thread/owner scoping as a completed run, so a durable thread
  reflects reality. Partially streamed *tool calls* are dropped (half a JSON
  arguments string is not a usable record). With the default
  `NullConversationStore`, nothing is saved.
- **The cancellation is audited.** The configured
  [`AuditLogger`][django_ag_ui.AuditLogger] receives a run-level
  [`AuditEvent`][django_ag_ui.AuditEvent] with `tool_name="agent.run"`,
  `success=False`, and an `error` starting with `"cancelled:"` —
  distinguishable from tool failures in logs/Sentry without widening the
  protocol. `duration_ms` measures run start → cancellation. A run that times
  out, is stopped or fails is recorded the same way, a failure with an `error`
  starting with `"run failed:"`. The record [names whom the run acted
  as](#whom-a-record-names).
- **Cancellation is never swallowed.** The guard re-raises after observing;
  failures inside the persist/audit step are logged and do not replace the
  cancellation.

There is no setting to turn this off — cancellation handling is
transport-level, and partial persistence simply follows the store you already
configured (matching the client, which keeps the partial assistant bubble).

## The MCP toolset bridge

With the [`[mcp]` extra](installation.md#the-mcp-extra) installed and
[`mcp_server=`](configuration.md#mcp_server) set, the view builds a
per-request `MCPToolset` — a Pydantic-AI toolset (an `AbstractToolset`
subclass) from django-spec-agents that exposes a django-spec-mcp server's tools
to the agent **in-process**, with no network MCP hop.

- Tool schemas are sourced from the server's own `tools/list` (via its public
  `MCPServer.list_tools`), so the agent sees the full advertised `inputSchema`
  the server builds from each spec's declared parameters.
- Execution routes through the server's public `MCPServer.acall_tool`, its
  in-process transport surface, so the kernel's argument validation and each
  spec's permissions are honoured exactly as over HTTP.
- A business-rule refusal comes back as a failed call carrying the service's
  sentence, and a value the spec refuses as a retry naming the argument, rather
  than either reading as a successful result.
- A permission check refusing the acting user ends the run: the bridge raises
  Django's `PermissionDenied`, which the failure policy passes through, so the
  stream closes on `RUN_ERROR` rather than handing the model a failed call to
  answer.
- The toolset hands the Django `request` and `request.user` to those methods, so
  the agent acts as the **logged-in AG-UI user**.

The bridge is imported lazily, only when `mcp_server=` is set, keeping
`django_spec_mcp` an optional dependency.
