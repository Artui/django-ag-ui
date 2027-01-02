from __future__ import annotations

from datetime import timedelta

A2UI_ACTIVITY_TYPE = "a2ui-surface"
"""``activity_type`` of an A2UI surface, the value ``@ag-ui/a2ui-middleware`` emits.

A client that renders A2UI matches on it; one that does not ignores the event.
"""

A2UI_SURFACE_ID_PREFIX = "a2ui-surface-"

ENQUEUED_MESSAGES_ACTIVITY_TYPE = "pydantic_ai_enqueued_messages"
"""``activity_type`` pydantic-ai streams a ``RunContext.enqueue`` delivery under."""

ANSWER_KEY_HEX_LENGTH = 40

ANSWER_KEY_PREFIX = "ans-"
"""What an answer's thread id starts with, before ``ANSWER_KEY_HEX_LENGTH`` characters of a hash."""

CLIENT_FILES_KEY = "django_ag_ui_client_files"
"""The metadata key of a request for the digests of the inline files its prompt was posted with."""

CLIENT_METADATA_KEY = "django_ag_ui_client_metadata"
"""The metadata key of a request for the metadata its prompt was posted with."""

SAVED_RUN_ACTIVITY_TYPE = "ag_ui.saved_run"
"""``activity_type`` of the record a stored thread keeps of the run that last saved it.

Its content is ``{"run": <run id>, "last": <id of the thread's last message>}``. Only the
server writes it, and no client is sent it.
"""

MCP_APPS_ACTIVITY_TYPE = "mcp-apps"
"""``activity_type`` of the activity a tool's MCP Apps view streams and is stored under."""

CONNECT_DOMAINS_FIELD = "connectDomains"
"""The key of a connector view activity's content that lists the origins its view may reach."""

A2UI_VERSION_1_0 = "1.0"
"""The ``version`` an A2UI 1.0 operation is stamped with, the only one a saved widget holds."""

A2UI_RENDER_TOOL_NAME = "render_a2ui"
"""The name the server's A2UI tool is offered under, the middleware's own."""

SUBAGENT_STOPPED_OUTPUT = (
    "A person stopped the sub-agent '{agent}' before it finished; there is no result. "
    "Do not delegate this task again unless the person asks."
)
"""What the parent model is told in place of the result of a delegation a person stopped."""

PLACE_CONTEXT = "place"
"""The ``RunAgentInput.context`` description of the page the user is on; its JSON may name
a ``route_id``, which picks the guides a run offers and loads."""

DETACH_PROP = "detach"
"""The ``RunAgentInput.forwardedProps`` key by which a client asks its run to outlive it."""

SERVER_RUN_PROTOCOL = "1.0"
"""The AG-UI version declared on a run input the server builds, which no client posted.

Pydantic AI sends a cancelled run's ``cancelled`` outcome only to a run input that declares
1.0. Every web component release that follows such a run reads it with a 1.0 client."""

RUN_LEASE = timedelta(seconds=30)
"""How long a run's claim on its thread holds unless its owner renews it."""

RUN_HEADLESS_SPEC = "run_headless"
"""The name a queued headless start enqueues its spec under, unless the runner says."""

QUEUED_RUN_LEASE = timedelta(minutes=10)
"""How long a queued run's claim waits for a worker to take it up, unless the runner says."""

QUEUED_INPUT_EVENT = "ag_ui.queued_input"
"""The CUSTOM event name a queued start logs what its worker needs under, ahead of the run."""

THREAD_STORED = "thread_stored"
"""The key under which that event says that the run's thread was stored when it was enqueued."""

THREAD_BEFORE_RUN_EVENT = "ag_ui.thread_before_run"
"""The CUSTOM event name a run logs the thread it began on under; no client is sent it."""

A2UI_SCHEMA_CONTEXT_DESCRIPTION = (
    "A2UI Component Schema — available components for generating UI surfaces. "
    "Use these component names and properties when creating A2UI operations."
)
"""The ``RunAgentInput.context`` description an A2UI renderer posts its catalog under.

Verbatim from ``@ag-ui/a2ui-middleware``: the entry is found by this exact
string, and its ``value`` is the catalog as JSON (``catalogId``, ``components``
and, for 1.0, ``protocolVersion``).
"""

A2UI_RENDER_GUIDE_1_0 = """\
## How to call render_a2ui

You MUST provide ALL required arguments when calling render_a2ui:

- **surfaceId** (string, required): Unique ID for the surface (e.g. "sales-dashboard").
- **components** (array, REQUIRED): A2UI 1.0 flat component array. NEVER omit this.
- **data** (object, optional): Initial data model for path-bound component values.

Note: the catalog id is set by the host, not by you. Do not include a catalogId argument.

### Component format (1.0 flat)

Components are a flat array — children are referenced by ID, not nested:
- Every component has `id` (unique) and `component` (type name from the available catalog).
- The root component MUST have `id: "root"`.
- Properties go directly on the component object.
- Use `children: ["id1", "id2"]` for multiple children, `child: "id"` for a single child.

### Minimal example

```json
{
  "surfaceId": "my-dashboard",
  "components": [
    { "id": "root", "component": "Column", "children": ["title", "row1"] },
    { "id": "title", "component": "Title", "text": "Overview" },
    { "id": "row1", "component": "Row", "children": ["m1", "m2"], "gap": 16 },
    { "id": "m1", "component": "Metric", "label": "Users", "value": "1,200" },
    { "id": "m2", "component": "Metric", "label": "Revenue", "value": "$50K" }
  ]
}
```

### Key rules

1. NEVER call render_a2ui without the `components` array — the UI will be empty.
2. Root must be a layout component (Column, Row, Card) — not Text or Button.
3. Component IDs must be unique. A component must NOT reference itself as child.
4. Only use component names from the Available Components schema in context.
5. For data binding use `{ "@path": "/key" }` (absolute) or `{ "@path": "key" }` (relative inside templates).
   A literal object with a "path" key is NOT a binding in 1.0. Call catalog functions with `{ "@call": "functionName", "args": { ... } }`.
6. For repeating content: `children: { componentId: "card-id", path: "/items" }` repeats per array item.
7. Button actions: `"action": { "event": { "name": "action_name", "context": { ... } } }` — event must be an object.
8. No placeholder images — only use real URLs or Icon components."""  # noqa: E501
"""The usage guide for ``render_a2ui`` under protocol 1.0, ``@ag-ui/a2ui-middleware`` 0.0.16.

Verbatim from ``RENDER_A2UI_TOOL_GUIDELINES("render_a2ui", "1.0")``, delivered as the tool's
instructions, not through the run-context block.
"""

A2UI_RENDER_GUIDE_V0_9 = """\
## How to call render_a2ui

You MUST provide ALL required arguments when calling render_a2ui:

- **surfaceId** (string, required): Unique ID for the surface (e.g. "sales-dashboard").
- **components** (array, REQUIRED): A2UI v0.9 flat component array. NEVER omit this.
- **data** (object, optional): Initial data model for path-bound component values.

Note: the catalog id is set by the host, not by you. Do not include a catalogId argument.

### Component format (v0.9 flat)

Components are a flat array — children are referenced by ID, not nested:
- Every component has `id` (unique) and `component` (type name from the available catalog).
- The root component MUST have `id: "root"`.
- Properties go directly on the component object.
- Use `children: ["id1", "id2"]` for multiple children, `child: "id"` for a single child.

### Minimal example

```json
{
  "surfaceId": "my-dashboard",
  "components": [
    { "id": "root", "component": "Column", "children": ["title", "row1"] },
    { "id": "title", "component": "Title", "text": "Overview" },
    { "id": "row1", "component": "Row", "children": ["m1", "m2"], "gap": 16 },
    { "id": "m1", "component": "Metric", "label": "Users", "value": "1,200" },
    { "id": "m2", "component": "Metric", "label": "Revenue", "value": "$50K" }
  ]
}
```

### Key rules

1. NEVER call render_a2ui without the `components` array — the UI will be empty.
2. Root must be a layout component (Column, Row, Card) — not Text or Button.
3. Component IDs must be unique. A component must NOT reference itself as child.
4. Only use component names from the Available Components schema in context.
5. For data binding use `{ "path": "/key" }` (absolute) or `{ "path": "key" }` (relative inside templates).
6. For repeating content: `children: { componentId: "card-id", path: "/items" }` repeats per array item.
7. Button actions: `"action": { "event": { "name": "action_name", "context": { ... } } }` — event must be an object.
8. No placeholder images — only use real URLs or Icon components."""  # noqa: E501
"""The usage guide for ``render_a2ui`` under protocol v0.9, ``@ag-ui/a2ui-middleware`` 0.0.16.

Verbatim from ``RENDER_A2UI_TOOL_GUIDELINES("render_a2ui", "v0.9")``, delivered as the tool's
instructions, not through the run-context block.
"""


NAMED_BY_SERVER_FIELD = "named_by_server"
"""The ``metadata`` key set to ``true`` on a message a host stored with no id and the server named.

A client that did not read the stored thread does not know such a message, so a post without it
leaves it in the thread. The model reads it only where the client posts it.
"""

SENT_BY_TOOL_FIELD = "sent_by_tool"
"""The ``metadata`` key set to ``true`` on a message a host tool sent itself, streamed and stored.

A tool sends one by putting AG-UI message events in its ``ToolReturn.metadata``. The thread
keeps it where it streamed, and a later run leaves every message carrying the mark out of what
the model reads. It is absent on a message the model gave. A client can set it on what it posts,
so it is no proof of who wrote a message.
"""

MAX_RUN_MENTIONS = 20
"""How many mentions one run resolves, the newest messages' first; the rest are not told."""

MAX_MENTION_MATCHES = 50
"""How many matches one search of ``mentions/`` sends."""

MAX_MENTION_QUERY_CHARS = 200
"""The longest ``q`` that ``mentions/`` searches for; a longer one matches nothing."""

MAX_MENTION_TEXT_CHARS = 500
"""How much of one mention's resolved text reaches the model."""

MENTION_NOT_RESOLVED = "not found or not permitted"
"""What the agent is told of a mention that did not resolve, the same whichever it was."""

CONTRACT_VERSION = 1

# The WC contract's surface names, in its order, each served when its route is mounted.
SURFACE_ROUTES = (
    ("threads", "threads"),
    ("thread-runs", "thread_events"),
    ("runs", "runs"),
    ("tools", "tools"),
    ("skills", "skills"),
    ("skill-editor", "skill_editor"),
    ("routines", "routines"),
    ("attachments", "attachments"),
    ("transcribe", "transcribe"),
    ("connectors", "connectors_available"),
    ("mcp-apps", "mcp_apps"),
    ("widgets", "widgets"),
    ("mentions", "mentions"),
    ("named-agents", "named_agents"),
)

MAX_MAGNITUDE = 1e15
"""Largest absolute value a point may carry.

Finite is not sufficient. Two finite extremes still give an infinite *range*,
and the client divides by that range to scale -- yielding ``NaN`` in every
coordinate. It bounds magnitude to keep the range finite; so must this side.
"""

MAX_POINTS = 20_000
"""Most points a spec may carry, counting every series.

The client refuses more, because building the SVG for a spec that large blocks
the browser's main thread and, in a stored transcript, does so again on every
reload.
"""

MAX_LABELS = 2_000
"""Most labels a spec may carry, regardless of how many series read them.

A separate bound from ``MAX_POINTS`` because it answers a different question:
that one bounds the *data*, this one bounds the *DOM*. Every label emits an axis
text node whatever the series count, so a single-series spec well inside the
point budget can still ask the browser for tens of thousands of nodes -- and,
being in the transcript, ask again on every reload. One number cannot cover
both, which is why the client carries two and so does this side.
"""

__all__ = [
    "A2UI_ACTIVITY_TYPE",
    "A2UI_RENDER_GUIDE_1_0",
    "A2UI_RENDER_GUIDE_V0_9",
    "A2UI_RENDER_TOOL_NAME",
    "A2UI_SURFACE_ID_PREFIX",
    "A2UI_VERSION_1_0",
    "ANSWER_KEY_HEX_LENGTH",
    "ANSWER_KEY_PREFIX",
    "CONNECT_DOMAINS_FIELD",
    "CONTRACT_VERSION",
    "DETACH_PROP",
    "ENQUEUED_MESSAGES_ACTIVITY_TYPE",
    "MAX_MENTION_MATCHES",
    "MAX_MENTION_QUERY_CHARS",
    "MAX_MENTION_TEXT_CHARS",
    "MAX_RUN_MENTIONS",
    "MCP_APPS_ACTIVITY_TYPE",
    "MENTION_NOT_RESOLVED",
    "PLACE_CONTEXT",
    "QUEUED_INPUT_EVENT",
    "QUEUED_RUN_LEASE",
    "RUN_HEADLESS_SPEC",
    "RUN_LEASE",
    "SERVER_RUN_PROTOCOL",
    "THREAD_BEFORE_RUN_EVENT",
    "THREAD_STORED",
    "NAMED_BY_SERVER_FIELD",
    "SENT_BY_TOOL_FIELD",
    "A2UI_SCHEMA_CONTEXT_DESCRIPTION",
    "MAX_LABELS",
    "MAX_MAGNITUDE",
    "MAX_POINTS",
]
