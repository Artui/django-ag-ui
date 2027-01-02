# django-ag-ui

[![CI](https://github.com/Artui/django-ag-ui/workflows/tests/badge.svg)](https://github.com/Artui/django-ag-ui/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/django-ag-ui.svg)](https://pypi.org/project/django-ag-ui/)
[![Python versions](https://img.shields.io/pypi/pyversions/django-ag-ui.svg)](https://pypi.org/project/django-ag-ui/)
[![Django versions](https://img.shields.io/pypi/djversions/django-ag-ui.svg)](https://pypi.org/project/django-ag-ui/)
[![Docs](https://img.shields.io/badge/docs-artui.github.io-blue.svg)](https://artui.github.io/django-ag-ui/)
[![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/Artui/django-ag-ui/gh-pages/coverage.json)](https://github.com/Artui/django-ag-ui/actions/workflows/tests.yml)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![License](https://img.shields.io/pypi/l/django-ag-ui.svg)](LICENSE)

Serve a [Pydantic AI](https://ai.pydantic.dev) agent from your Django project.

Register functions as tools, mount one URL, and any front end that speaks the open
[AG-UI](https://docs.ag-ui.com) protocol can stream the conversation. Tools run as the
signed-in Django user, and anonymous requests are refused unless you allow them.

![Asked to move an event on a scheduling board, the agent asks for confirmation and then moves it](https://raw.githubusercontent.com/Artui/django-ag-ui/main/docs/images/board-assistant.gif)

Stored conversations, file uploads, voice input and rate limiting are there when you turn
them on. For the browser half, use
[`@artooi/agents-web-components`](https://github.com/Artui/agents-web-components), shown
above, or any AG-UI client. If you want an agent in the Django admin, start with
[`django-admin-agent`](https://github.com/Artui/django-admin-agent), which is built on this.

Alpha: the API may change between minor releases.

**Full documentation:** <https://artui.github.io/django-ag-ui/>

```bash
pip install "django-ag-ui[anthropic]"   # or [openai], or [google]
# or, with uv:
uv add "django-ag-ui[anthropic]"
```

> The core deps are `django-spec-agents`, `pydantic-ai-slim[ag-ui]` and
> `ag-ui-protocol`. Slim ships no
> model-provider library — pick one via a provider extra (`anthropic` /
> `openai` / `google`).

> **ASGI required.** The agent endpoint streams Server-Sent Events, which the
> sync WSGI worker can't serve — deploy under Daphne / Uvicorn.

---

## Quick start

Register a read-only tool, mount the endpoint, and point a browser AG-UI client
at it.

```python
# tools.py
from django_ag_ui import ToolRegistry, tool

registry = ToolRegistry()


@tool(registry)
def count_active_users() -> int:
    """How many users are currently active."""
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(is_active=True).count()
```

```python
# urls.py
from django.urls import path

from django_ag_ui import AGUIServer

from .tools import registry

urlpatterns = [
    path("agent/", AGUIServer(registry).urls),
]
```

```python
# settings.py
DJANGO_AG_UI = {
    "MODEL": "anthropic:claude-sonnet-5-6",  # any Pydantic-AI model string
    # "API_KEY": os.environ["ANTHROPIC_API_KEY"],  # else inferred from env
    # "MODEL_SETTINGS": {"anthropic_effort": "high"},
}
```

`POST`ing an AG-UI `RunAgentInput` to `/agent/` now streams the agent's run.
Frontend-declared tools in the request are merged into the agent's catalog
automatically; server-side tools run in-process. See the
[docs](https://artui.github.io/django-ag-ui/) for the full settings reference,
the persistence stores, and the MCP bridge.

## Features

- **Async AG-UI endpoint** — `DjangoAGUIView` wraps Pydantic-AI's `AGUIAdapter`
  and returns a `StreamingHttpResponse` of AG-UI events (SSE). Conversation
  state rides in each request, so there's no cross-request session store and
  multi-worker deployments are safe by default.
- **Typed tool registry** — register plain callables with `@tool`; JSON Schema
  is derived from their signatures. `destructive=` / `category=` / `confirm=` /
  `summary=` metadata surface as `x-destructive` / `x-category` / `x-confirm` /
  `x-summary` extensions for client-side gating.
- **Configurable agent** — the `DJANGO_AG_UI` settings cover the scalars (the
  model, `MODEL_SETTINGS`, `RETRIES`, an explicit `API_KEY`), and collaborators
  are constructor arguments on `AGUIServer`: `toolsets=` / `capabilities=`,
  `provider=`, and an `agent_factory=` escape hatch for full control of
  construction.
- **Authentication, closed by default** — every route refuses anonymous
  requests (`401`) until you say otherwise, and a `get_user(request)` hook
  establishes the user tools, the MCP bridge, and conversation ownership
  act as. See [Security defaults](#security-defaults).
- **One-object mounting** — an `AGUIServer(registry, …)` config object exposing a
  namespaced `.urls`, mounted the `admin.site` way with
  `path("agent/", server.urls)`. It builds the agent view and every sub-view from
  the registry passed **once**, and forwards one auth policy to all of them.
- **Skills** — a `SkillRegistry` / `SkillSpec` catalog of pre-defined prompts
  served at `<prefix>skills/` (via `AGUIServer(..., skills=...)`), surfaced by the
  web component as chips and a `/`-command palette.
- **Tool metadata catalog** — a read-only `ToolsView` served at `<prefix>tools/`
  (mounted automatically by `AGUIServer`), giving the web component
  (`data-tools-url`) friendly card labels for server-side tools whose schema never
  reaches the browser.
- **Rate limiting** — a `throttle` hook on the agent endpoint (`consume(request)`
  → `Retry-After` seconds or `None`), with a cache-backed `FixedWindowThrottle`
  shipped; runs after authentication, so a limiter keys on the acting user.
  `headless_throttle` limits the runs nobody posted, and `before_run` may refuse a
  posted one with a response of yours.
- **Audit boundary** — an `AuditLogger` Protocol (`Null` / `Logging` shipped,
  your own passed as `audit_logger=`) records every server-side tool call.
- **Opt-in conversation persistence** — a `ConversationStore` Protocol with a
  no-op default, a ready-made model-backed store, and an abstract base for your own.
- **Thread history** — the store can `list` and `rename` a user's threads, and a
  `ThreadsView` served at `<prefix>threads/` (mounted by `AGUIServer` when a store
  is active) backs a chat-history drawer (owner-scoped GET list / GET messages / PATCH
  rename / DELETE). An opt-in `django_spec_agents.contrib.store` app ships a ready-made
  durable model + `DefaultConversationStore` (add it to `INSTALLED_APPS` and
  `migrate`); the base package still ships no model.
- **File uploads** — an `AttachmentStore` Protocol (owner-scoped, off by default)
  with an `AttachmentsView` served at `<prefix>attachments/` (mounted by
  `AGUIServer` when a store is active; server-validated POST upload / owner-checked
  GET download / DELETE). Uploads travel as lightweight refs, and a per-request
  `read_attachment` tool lets the agent read the bytes server-side. The same
  `contrib.store` app ships a `Storage`-backed `DefaultAttachmentStore`.
- **Voice input** — a `TranscriptionBackend` Protocol (off by default) with a
  `TranscribeView` served at `<prefix>transcribe/` (mounted by `AGUIServer` when a
  backend is active; multipart audio in, `{"text"}` out). An
  opt-in `OpenAITranscriptionBackend` works against any OpenAI-compatible
  `/audio/transcriptions` endpoint (the `[openai]` extra).
- **Model reasoning** — when a reasoning model is configured to think (via
  `MODEL_SETTINGS`), its chain-of-thought streams to the client as standard
  AG-UI reasoning events (pure pass-through); `FORWARD_REASONING = False` keeps
  it server-side.
- **Survives an idle proxy** — the SSE response carries a heartbeat comment
  whenever the run has been silent for `HEARTBEAT_SECONDS` (default 15s), so a
  load balancer counting idle seconds does not sever a stream mid-answer. An AWS
  ALB's `idle_timeout` and nginx's `proxy_read_timeout` both default to 60.
- **Reach external tools** — compose any Pydantic-AI toolset, including an
  in-process [django-spec-mcp](https://github.com/Artui/django-spec-mcp) bridge
  (`mcp_server=`, the `[mcp]` extra) so the agent calls an MCP server's tools
  without a network hop.
- **Spec tools, no MCP hop** — pass `service_specs=` a `name → spec` mapping
  of [django-service-specs](https://github.com/Artui/django-service-specs) specs,
  and the agent calls them in-process via
  [`django-spec-agents`](https://github.com/Artui/django-spec-agents)'
  `SpecCapability` (the `[specs]` extra) — permission-checked, acting as the
  logged-in user, with the spec conventions taught to the model.
- **A2UI surfaces** — opt in with `DJANGO_AG_UI["A2UI"] = {"ENABLED": True}` and
  the `[a2ui]` extra: the model gets a validated `render_a2ui` tool, with the
  middleware's usage guide, for the catalog the client posts, and a click on a
  surface comes back as a user turn under the middleware's id and name (its
  content adds an optional `userMessage` lead to the middleware's
  `A2UI user action:` block).
- **Saved widgets** — `AGUIServer(widgets=WidgetMount(...))` keeps a surface the agent drew outside
  the chat: save it, pin it, read its data again as each viewer with no model in the loop, and let
  its buttons call a tool once the viewer agrees, share it later or take it back
  ([guide](https://artui.github.io/django-ag-ui/widgets/)).
- **Mentions** — `AGUIServer(mentions=[MentionSource(...)])` says what `@` and `#` find in the
  composer and what the agent is told of it, resolved again on every run as its user; a named
  agent found by name or handle with `agent_mention_source(...)` is one the run may hand work to
  ([guide](https://artui.github.io/django-ag-ui/mentions/)).
- **Named agents** — `AGUIServer(named_agents=NamedAgent, named_agent_editor=True)` lists the agents
  people know by name, and lets those your policy admits create them, edit them, turn them on and off
  and limit them ([guide](https://artui.github.io/django-ag-ui/named-agents/)).
- **100% test coverage**, type-checked, Python 3.11–3.14, Django 4.2–6.0.

## Security defaults

An agent endpoint is not an ordinary view: **server-side tools act as
`request.user`**, so who reaches the endpoint decides what the model can read
and change. Three defaults are worth knowing before you deploy.

### 1. Anonymous requests are refused

`require_authenticated` defaults to `True` on the agent endpoint **and on every
sub-view `AGUIServer` mounts** — the tool and skill catalogs, the thread drawer,
the attachment routes, transcription, the run index. An anonymous request gets
`401` with JSON `{"error": "authentication required"}`.

```python
AGUIServer(registry, require_authenticated=False)  # serve anonymous runs
```

Waiving it is a real choice for a public demo assistant with no user-scoped
tools. It is the wrong choice anywhere the tools read user data: without an
authenticated user, `request.user` is `AnonymousUser` and every visitor shares
one identity.

### 2. Establish the acting user with `get_user`

Refusing anonymous callers is not the same as knowing *who* is calling. Django's
auth middleware answers that for cookie-authenticated sites; for token clients,
pass a hook. It may be **sync or async** — a sync hook runs off the event loop,
so a plain ORM lookup is fully supported:

```python
def get_user(request):
    token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    return Token.objects.select_related("user").get(key=token).user


AGUIServer(registry, get_user=get_user)
```

Its return value is assigned onto `request.user`. A hook that raises propagates
as a 500 — return `AnonymousUser` (or `None`) for a clean `401` instead. An
`authorize=` predicate runs after the user is established and denies with `403`
(JSON, never an HTML login redirect), which is the seam for a staff gate.

### 3. CSRF is exempt unless you say otherwise

AG-UI clients typically authenticate by header (Bearer / API key), where CSRF
does not apply — so the view is CSRF-exempt by default.

Whatever you answer covers the **whole mount**: the run endpoint, the catalogs,
and the write routes (attachment upload / delete, thread rename / delete,
transcribe) all resolve the same flag. The one exception is the skill editor, which is
CSRF-checked unless you state `csrf_exempt=True`.

**If your deployment authenticates with session cookies, that default is
wrong for you.** Tools act as `request.user`, so a cookie-authenticated endpoint
with CSRF off lets any third-party page drive the agent as whoever is logged in
— mitigated, but not eliminated, by Django's default `SameSite=Lax` cookie.

```python
AGUIServer(registry, csrf_exempt=False)  # and send X-CSRFToken from the client
```

Leaving `csrf_exempt` unset *and* passing no `get_user` hook emits a
`RuntimeWarning` when the endpoint is built. That combination says nothing about
how requests authenticate, and the likeliest reading is the dangerous one. It is
the case the `require_authenticated` default cannot see — those requests *are*
authenticated. Any of three answers settles it and silences the warning:
`csrf_exempt=False`, `csrf_exempt=True` (deliberately exempt), or a `get_user`
hook.

### Anonymous requests and the stores

The model-backed stores refuse anonymous thread / attachment operations unless
built with `allow_anonymous=True` (which buckets per browser session). Owner
scoping alone cannot isolate anonymous visitors from one another — they have no
user id — so prefer an authenticated endpoint over `allow_anonymous=True`
whenever a store persists.

## License

MIT — see [LICENSE](LICENSE).
