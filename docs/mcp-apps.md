# MCP Apps views

An [MCP App](https://modelcontextprotocol.io/extensions/apps/overview) is an interactive
HTML view an MCP server links to one of its tools. When the agent calls such a tool, the
run streams an `mcp-apps` activity naming the view's `resourceUri` and, when the toolset
was given one, its `serverId`. The view runs in the browser and cannot reach the MCP
server, so the host relays two kinds of request for it: loading the view's HTML
(`resources/read`), and the view's own tool calls (`tools/call`).

!!! info "The contract"
    The wire shape is the web component's [MCP Apps bridge contract](https://artui.github.io/agents-web-components/contract/mcp-apps/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this page covers what
    django-ag-ui adds and how to configure it.

`AGUIServer` mounts that relay as `mcp-apps/`, beside `tools/`:

```python
urlpatterns = [path("agent/", server.urls)]  # POST /agent/mcp-apps/
```

It reverses as `reverse("ag_ui:mcp_apps")`.

## The request

```http
POST /agent/mcp-apps/
Content-Type: application/json

{"serverId": "mcp", "method": "tools/call", "params": {"name": "bump", "arguments": {"n": 1}}}
```

```json
{"serverId": "mcp", "method": "resources/read", "params": {"uri": "ui://counter/view"}}
```

Only `tools/call` and `resources/read` are relayed. The route acts as `request.user`, and
it never reads or writes the conversation: a view's calls are not turns, and the model
does not see them.

## The answer

A relayed call answers `200` with `{"result": ...}`, the MCP result in wire form (a
`CallToolResult` or a `ReadResourceResult`), to be handed to the view as it is. A tool
result with `isError: true` is still a `result`.

Anything the route cannot relay answers `{"error": {"code": ..., "message": ...}}` with
a JSON-RPC code:

| Case | HTTP | `code` |
| --- | --- | --- |
| The body is not JSON | 200 | `-32700` |
| The body, `serverId`, `params`, `params.name` or `params.uri` has the wrong type | 200 | `-32602` |
| `method` is neither `tools/call` nor `resources/read` | 200 | `-32601` |
| No toolset, or more than one, has `id == serverId` | 200 | `-32602` |
| The toolset has no app method for `method` | 200 | `-32601` |
| The toolset refuses the call (a model-only tool, an unknown URI, a permission) | 200 | the toolset's own code |
| The toolset fails without a code (a network error) | 200 | `-32603` |
| A connector's view, and the caller has no credential for it, or it cannot be read or refreshed | 200 | `-32001` |
| A connector's view calls a tool its connector refuses (not allowed, not approved, changed, not visible to apps, too slow or too large) | 200 | `-32602` |
| The caller is not authenticated | 401 | `-32001` |
| The `authorize=` predicate refuses the caller | 403 | `-32006` |

A `GET` answers `405`.

## Authorisation

The route takes the endpoint's own authorisation and CSRF policy, the one `tools/` takes:
`require_authenticated`, `get_user`, `authorize` and `csrf_exempt` on `AGUIServer`. The
run endpoint's `throttle=` is not applied, as it is not to `tools/`: one limiter is one
counter, and a view's calls would spend the run budget. A `tools/call` runs a service per
request, so give the route its own limiter with `mcp_apps_throttle=`, the same `Throttle`
seam, answering the same `429`:

```python
AGUIServer(
    registry,
    throttle=FixedWindowThrottle(max_runs=20, per_seconds=60),
    mcp_apps_throttle=FixedWindowThrottle(max_runs=120, per_seconds=60, namespace="mcp_apps"),
)
```

Every call that passes authorisation is recorded through the endpoint's `audit_logger=`,
refused ones included: `tool_name` is `mcp_apps.tools/call` or `mcp_apps.resources/read`
(`mcp_apps` for a request naming neither), `arguments_repr` is the JSON of `serverId`
and `params`, and `error` holds the code and message. Where the failure had no code of its
own, or a connector's credential could not be read, the message is replaced by the class names
of the exception, its causes and a group's members, and the file and line it was raised at:
`-32603: ConnectError, OSError (raised at /srv/app/tools.py:41)`. The exception's own text is
not recorded, since it can quote a URL that holds a key. The record's `chain` and `impersonated` are always `None`: the route builds no run
and never calls `deps_factory=`, so a view's call acts as the request's own user, even in a
thread whose runs act as a named agent or as somebody else.

## Which toolsets answer

The route looks for the toolset whose `id` equals `serverId` among:

- the agent's toolsets (`toolsets=`, or those an `agent_factory=` agent carries);
- the in-process bridge `mcp_server=` builds for the request, whose id is always `"mcp"`.

Wrapper toolsets (`prefixed`, `filtered`, `approval_required`, a combined toolset) are
unwrapped to the toolset that does the work, and the view's call goes straight to it.
So a wrapper's filter or approval does not apply to a view's call, as pydantic-ai's own
`call_tool_for_app` skips `process_tool_call`. A dynamic toolset built by a function has
nothing to find until a run builds it, so the route cannot reach it.

The found toolset is called duck-typed, through its `call_tool_for_app(name, arguments)`
and `read_resource_for_app(uri)`: pydantic-ai's `MCPToolset` and django-spec-agents'
in-process bridge both have them. Visibility is the toolset's to enforce: each refuses a
tool whose `_meta.ui.visibility` leaves out `"app"`.

### The in-process bridge

With `mcp_server=`, the bridge is built per request, so a view's call runs as the
request's user, under the spec's own permissions. A tool the `@tool` registry shadows is
left out of the bridge, for a view as for a run.

### A remote `MCPToolset`

A pydantic-ai `MCPToolset` (from `pydantic_ai.mcp`, with `pydantic-ai-slim[mcp]`)
pointing at a remote server needs an explicit `id=`:

```python
server = AGUIServer(registry, toolsets=[MCPToolset("https://mcp.example.com/mcp", id="billing")])
```

Without one the toolset takes its id from the URL's hostname, but the `mcp-apps` activity
carries a `serverId` only for an id that was given, so the browser has nothing to route
the view's calls by.

A remote toolset is built once and shared by every run of the agent, so it connects as
its own configured identity (its headers or token), not as `request.user`. Any user the
route admits reaches every tool that server shows to apps, and every resource it serves:
gate the route with `authorize=`, or give the server an identity that may only do what
every admitted user may.

### A connector's view

A user-added remote server ([Connectors](connectors.md)) streams its views with a
`serverId` of `connector-<pk>`. The route answers one only when the mount opts in with
`ConnectorMount(views=True)`; without it every `connector-` server is `-32602`, and the
browser keeps the view withheld. With it, each request:

- resolves the connector again through `policy.visible(request)`, and only while it is
  enabled, so a connector removed, hidden or turned off after its view was drawn answers
  nothing: `-32602`, "This connector is not available to you now.", the same as for one that
  never existed and on a mount without `views=True`;
- relays `resources/read` and `tools/call`, each only to the connector the `serverId`
  names: a view never reaches another connector, nor a host toolset whose `id` happens to
  start with `connector-`;
- reads and calls as `request.user`, with the credential a run of theirs would use (their
  own, or the connector's shared one, a token pair refreshed first). Without one it answers
  `-32001` "Connect &lt;name&gt; to see this view" ("to use this view" on a call). A store
  that raises, or a token pair whose refresh fails, is `-32001` "Sign in to &lt;name&gt;
  again to see this view" ("to use", on a call), as the editor's `needs_sign_in`; a
  refresh slower than `view_timeout` (`call_timeout` on a call) is still `-32603`;
- reads through `ConnectorToolset.read_view`: only the `ui://` URI approved with a tool
  the connector allows, one `text/html;profile=mcp-app` item, within the connector's
  `max_view_bytes`, all inside `view_timeout`, refresh included. A refusal is `-32602`
  with its reason, a timeout `-32603`, the server's own error passes through coded;
- calls through `ConnectorToolset.call_tool_for_view`, never the server's toolset itself:
  only a tool the connector allows, approved as the server lists it now, and visible to
  apps, within `call_timeout` and `max_result_bytes`. The editor approves a view's
  app-only tools apart from the model's ([Connectors](connectors.md#the-editor)). A stored
  always-allow never covers a view's call: the browser asks the person on every call, and
  the route accepts it because it is authenticated and CSRF-checked. The published
  agents-web-components bridge still refuses a connector view's tool calls, until the
  release that opens them. A refusal is
  `-32602` with its reason, which the bridge relays to the view as an error;
- opens one MCP session, on a client of its own that it closes.

The `connector-` server id prefix is reserved for connectors: a host toolset's `id` must
not start with it, or the route and the browser would take its views for a connector's.

The audit entry adds `"connector": {"id": ..., "host": ...}` to `arguments_repr`. A call
records a second event, the toolset's own: the connector's tool name, `started_by="view"`,
`connector_id`, `connector_host` and the caller's `ip_address`.

The run marks the view as the connector's: its `mcp-apps` activity carries
`content.connector`, the `{id, name, host, editable, sharedCredential}` of the tool
call's `metadata.connector`, without its `canAlwaysAllow`, and `content.connectDomains`, the origins
`ConnectorMount(view_connect_domains=)` returns for that connector (none by default).
The browser draws only stamped connector views; a mount without `views=True` stamps
nothing. The stored activity keeps the stamp, as the connector and its `connectDomains`
were when the run ran, so a reopened thread draws the view; the route still decides every
read as the caller. Narrowing `view_connect_domains` later does not reach a stored view.
