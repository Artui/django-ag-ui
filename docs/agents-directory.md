# One home for several agents

A host that mounts more than one [`AGUIServer`][django_ag_ui.AGUIServer] (a chat page's
agent, the admin sidebar's, an MCP-backed one) can give a client one place to find them
all: [`AgentsDirectory`][django_ag_ui.AgentsDirectory] is a view built from those servers
and mounted once. It serves two routes:

!!! info "The contract"
    The wire shape is the web component's [agents directory and inbox contract](https://artui.github.io/agents-web-components/contract/agents/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this page covers what
    django-ag-ui adds and how to configure it.

- `GET agents/` lists each mount the caller may use, with its identity and URLs.
- `GET inbox/` merges each mount's own thread rows, newest first, with the same ETag
  polling and SSE as a mount's `threads/`.

```python
from django.urls import path

from django_ag_ui import AgentsDirectory

home = AgentsDirectory([spa_agent, admin_agent, mcp_agent])

urlpatterns = [
    path("agent/", spa_agent.urls),
    path("admin-agent/", admin_agent.urls),
    path("mcp-agent/", mcp_agent.urls),
    path("agents-home/", home.urls),
]
```

Every server needs its own `id=` and its own `namespace=`, and is mounted at the top of the
urlconf so `reverse("<namespace>:endpoint")` resolves; the constructor raises
`ImproperlyConfigured` for an empty list, a server without `id=`, a repeated `id` or a
repeated namespace. The directory's own namespace defaults to `ag_ui_agents`
(`reverse("ag_ui_agents:inbox")`).

## Who sees which mount

There is no policy of the directory's own. Each mount's `require_authenticated`,
`get_user` and `authorize` decide, exactly as they do on that mount's routes, and each runs
on **its own copy of the request**. That matters when the mounts authenticate differently:
a `get_user` assigns `request.user`, so a token mount checked first would otherwise make a
session mount list under the token's principal. With a copy per mount, each lists its own
principal's threads whatever the order.

A mount that denies the caller is left out of both routes, as if it were not there. When no
mount admits the caller, the answer is `401`, or `403` when every denial was `403`.

A mount's store can still refuse a caller its policy admits: a mount with
`require_authenticated=False` over an owner-scoped store lists an anonymous caller in
`agents/` but counts as a `403` denial in `inbox/`, just as its own `threads/` answers
`403`.

## One scope per mount

`DefaultConversationStore` keeps every mount's threads in one table, and a mount lists
every row its caller owns there. Two mounts on unscoped default stores that admit the same
principal therefore each list the other's threads, and `inbox/` shows every such thread
once per mount, under each `agent_id`. Give each mount its own `scope`, its own `id`:

```python
from django_spec_agents.contrib.store.default_conversation_store import (
    DefaultConversationStore,
)

spa_agent = AGUIServer(
    registry,
    id="spa",
    namespace="spa",
    conversation_store=DefaultConversationStore(scope="spa"),
)
admin_agent = AGUIServer(
    registry,
    id="admin",
    namespace="admin_agent",
    conversation_store=DefaultConversationStore(scope="admin"),
)
```

Each mount then lists, opens, renames and deletes only its own threads, and `inbox/` lists
each thread once. Scoping needs django-spec-agents 0.40.0, which this package floors on.
Threads saved before a mount had a scope stay in the unscoped partition, so giving an
existing mount a scope hides them from it.

Django's system checks warn, as `django_ag_ui.W001`, when two mounts of one mounted directory
hold a `DefaultConversationStore` with no scope. It is a warning, never an error. Mounts
that never admit the same principal, such as a token mount beside a session mount, already
list disjoint rows without a scope; for them silencing it is right:

```python title="settings.py"
SILENCED_SYSTEM_CHECKS = ["django_ag_ui.W001"]
```

## `agents/`

```json
{"agents": [{"id": "board", "name": "Board", "description": "The board agent",
  "endpoint": "/agent/", "tools_url": "/agent/tools/", "threads_url": "/agent/threads/",
  "runs_url": null, "skills_url": "/agent/skills/", "skill_editor_url": null,
  "routines_url": null, "attachments_url": null, "transcribe_url": null,
  "connectors_url": null, "capabilities_url": "/agent/capabilities/",
  "widgets_url": null, "mentions_url": null, "named_agents_url": null,
  "capabilities": {"identity": {"name": "Board", "description": "The board agent"},
    "transport": {"streaming": true, "resumable": false},
    "tools": {"supported": true, "clientProvided": true}}}]}
```

One entry per admitted mount, in the order the servers were given. A mount with no `name=`
is listed by its `id`, and one with no `description=` has an empty one. The URL keys are named
as django-admin-agent's sidebar context names them, each `null` for a route that mount does
not serve (`connectors_url` is `connectors/`, the base of the connector routes, `null` without `connectors=`, `capabilities_url` is
the mount's [`capabilities/`](#capabilities-document), `widgets_url` is `widgets/`, where the agent's [saved widgets](widgets.md) are, `null` without `widgets=`, `mentions_url` is `mentions/`, what the composer may [mention](mentions.md), `null` without `mentions=`, `named_agents_url` is `named-agents/`, the [named agents](named-agents.md) that run on this mount, `null` without `named_agents=`); which routes it serves is [`AGUIServer.routes()`][django_ag_ui.AGUIServer.routes].
Per-thread routes (`threads/<id>/events/`, `cancel/`, `read/`) are derived from
`threads_url`, as the web component does. The answer carries an ETag and answers a matching
`If-None-Match` with `304`; it does not stream, since the set changes only with a deploy or
a permission.

### Capabilities

Each entry's `capabilities` is what that mount declares of the AG-UI protocol's
[`AgentCapabilities`](https://github.com/ag-ui-protocol/ag-ui/blob/37b4da90/docs/spec/1.0/basic/capabilities.mdx), so a host can adapt
before a run: show an approval affordance, hide a reasoning panel, offer an upload button.
The protocol has no route of its own for it, so the directory carries it. It is
[`AGUIServer.agent_capabilities()`][django_ag_ui.AGUIServer.agent_capabilities], the SDK's
own `ag_ui.core.AgentCapabilities` model, dumped under its camelCase wire keys with unset
fields left out.

| Key | Declared | From |
| --- | --- | --- |
| `transport.streaming` | `true` | always: the endpoint answers in SSE |
| `transport.resumable` | `true` / `false` | a `run_store` and `RUN_TIMEOUT_SECONDS`: a run survives a dropped stream only when it detaches, which needs both, and `threads/<id>/events/` then replays the whole run and follows it (an authenticated run's; an anonymous run is not logged) |
| `tools` | `supported`, `clientProvided` | always: a browser run's posted tools reach the agent |
| `humanInTheLoop` | `supported`, `approvals`, `interrupts` | `TOOL_GUARD` enabled and no `agent_factory=` (a factory builds the agent the guard is composed into), `routine_authoring=True`, whose writes always ask, or `connectors=`, whose tools ask unless always allowed and which a run composes beside an `agent_factory=` agent too |
| `reasoning` | `{"supported": false}` | `FORWARD_REASONING` off, which drops every reasoning event |
| `multimodal.input.file` | `true` | an attachment store, which mounts `attachments/`, and an empty `ATTACHMENT_ALLOWED_TYPES`: `file` means arbitrary uploads, and a listed type makes `attachments/` refuse the rest with a `415` |
| `multiAgent.supported` | `true` | `inbound_queue=` (its threads run as child sessions); `child_threads=` only lists children, so declares nothing |
| `execution.maxExecutionTime` | milliseconds | `RUN_TIMEOUT_SECONDS` |
| `identity` | `name`, `description` | `name=`, `description=` |

`transport.resumable` cannot see the deployment: under WSGI a response cannot outlive
its request, so a mount with both still declares it while a dropped stream ends the run.

What a mount cannot know is left out, and the protocol reads an omitted field as "not
declared", never as "unsupported". So a mount with the guard off declares nothing about
approvals (a capability passed in `capabilities=` may still ask for one), one forwarding
reasoning declares nothing about it (whether any arrives is the model's), and the mount never
lists `multiAgent.subagents`. A host that knows more says so by
[overriding the method](#adding-what-the-mount-cannot-see). The declarations are
informative: the event stream stays authoritative, and a client still handles an interrupt
or a reasoning event it was not told to expect.

### Capabilities document

Each mount also serves `capabilities/` (route name `capabilities`, `GET`, always mounted, gated
by the mount's own policy as `tools/` is): the same `agent_capabilities()` body, plus three keys
of the web component's
[capabilities contract](https://artui.github.io/agents-web-components/contract/capabilities/):

```json
{"contractVersion": 1, "surfaces": ["threads", "tools", "mcp-apps"],
 "identity": {"name": "Board"}, "transport": {"streaming": true, "resumable": false},
 "tools": {"supported": true, "clientProvided": true}, "maxContextChars": 20000}
```

`contractVersion` is the contract version this release conforms to
(`django_ag_ui.constants.CONTRACT_VERSION`). `surfaces` names, in the contract's order, each
optional surface the mount serves, read from the mounted routes: `threads`, `thread-runs`
(`thread_events`, a run store), `runs`, `tools`, `skills`, `skill-editor`, `routines`,
`attachments`, `transcribe`, `connectors` (a mount with `connectors=`, editor or not, since
`connectors/available/` lets members connect), `mcp-apps`, `widgets`, `mentions` (a mount with `mentions=`, whose runs then read `metadata.mentions`) and `named-agents`. A host that mounts `capabilities_url` as a chat's
`data-capabilities-url` gets exactly the controls the mount serves.

`maxContextChars` is the mount's [`RUN_CONTEXT["MAX_CHARS"]`](configuration.md#run_context):
the most characters of client context the model is shown in one run, summed over the `value`
of every `context` entry and counted in Unicode code points, descriptions not counted. The
entries take the ceiling before the attachment manifest does, so the manifest never lowers it.
[Mentions](mentions.md) take it first, so a run that carries some leaves the entries less.
The key is left out when `CLIENT_CONTEXT` is off or `MAX_CHARS` is below 1, since no entry
then reaches the model.

A subclass overriding `agent_capabilities()` is served as it overrides; the three contract keys
are the mount's own. They are set last, and a `maxContextChars` the subclass declares is
dropped when the mount states none. A directory entry's `capabilities` never carries
`maxContextChars`: read it from the document.

#### Adding what the mount cannot see

Some of a mount's capabilities come from what it is handed rather than from its
configuration: [sub-agents](subagents.md) passed through `capabilities=`, or a tool guard a
host composes by hand. The mount declares none of them. A host that knows it has them
subclasses `AGUIServer` and overrides `agent_capabilities()`, which the directory calls on
the mount for every request. Start from `super()`, so the configuration's declarations
stay, and add to them:

```python
from ag_ui.core import AgentCapabilities, MultiAgentCapabilities, SubagentInfo

from django_ag_ui import AGUIServer


class DelegatingServer(AGUIServer):
    def agent_capabilities(self) -> AgentCapabilities:
        declared = super().agent_capabilities()
        multi_agent = declared.multi_agent or MultiAgentCapabilities()
        researcher = SubagentInfo(name="researcher", description="Finds sources")
        update = {"supported": True, "subagents": [researcher]}
        return declared.model_copy(update={"multi_agent": multi_agent.model_copy(update=update)})
```

Mounted as `DelegatingServer(...)` in place of `AGUIServer(...)`, its entry then carries
`"multiAgent": {"supported": true, "subagents": [{"name": "researcher", "description":
"Finds sources"}]}` beside what the configuration declared. A hand-composed guard is the
same move on `human_in_the_loop` with `HumanInTheLoopCapabilities`.

Three things the SDK will not catch for you:

- **Pass the SDK's models, never dicts.** `model_copy(update=...)` does not validate, so a
  dict value is stored as given and the entry fails to serialise: `agents/` answers `500`.
- **An update replaces a sub-model whole.** Copy the declared one (`declared.multi_agent or
  MultiAgentCapabilities()`) and update that, or a field the configuration set is lost.
- **The field is `subagents`.** The SDK's models accept unknown fields, so `sub_agents=`
  constructs without an error and is served under the wrong key.

What the override declares is informative too: the stream stays authoritative, and the
override is the host's word, not something the mount checks.

## `inbox/`

`{"threads": [...]}`, the body shape of a mount's `threads/`, so a client that reads one
reads the other. It holds every admitted mount's rows, exactly as that mount's `threads/`
would list them (status, interrupts, `run_id` where that mount serves `resume/<run_id>/`,
parent and routine included), each with `agent_id` whether or not the mount has a run store. Rows are ordered newest first by `updated_at`,
rows without one last, ties in server order.

`?limit=` caps each mount's share, clamped to that mount's `thread_list_limit`; nothing is
cut across mounts, so the inbox never hides a waiting thread its own mount would show.

Freshness is the same code as `threads/`
([Thread status](detached-runs.md#thread-status)): a strong ETag and `304` for a poller,
and under ASGI, with `Accept: text/event-stream`, a stream whose frames carry the polled
body as `data` and its ETag as `id`, `Last-Event-ID` skipping an unchanged first frame,
heartbeats from the directory's `config=` (`heartbeat_seconds`), and an end after five
minutes so the client reconnects and is checked again. Under WSGI the same request answers
as a poll.

The cost to plan for: one stream tick lists each admitted mount's threads and reads its
run store, every two seconds, per open stream.

## The seams it reads

The directory uses only public members of `AGUIServer`, which a host may call too:

- `namespace`: the URL namespace the mount reverses in.
- `conversation_store`: the store the mount lists threads through, which the system check
  reads.
- `routes()`: the names of the routes the mount serves.
- `capabilities_document()`: the `capabilities/` body.
- `await admits(request)`: the deny status the mount's policy answers, or `None`.
- `await thread_rows(request, limit=None)`: the mount's `threads/` rows with `agent_id`, or
  the deny status.
