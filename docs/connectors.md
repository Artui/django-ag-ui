# Connectors

A **connector** is a remote MCP server a user connects to their agent: Linear, a team
wiki, their own server. django-spec-agents (`django_spec_agents.connectors`, behind its
`[connectors]` extra) ships the model, the policy protocol, the URL policy and the
resolver that turns a caller's connectors into tools, each call asking the user unless
the tool is always allowed and the policy admits that. This
mount adds the per-run wiring, the editor, the authorization endpoints and what the
browser sees.

!!! info "The contract"
    The wire shape is the web component's [connectors contract](https://artui.github.io/agents-web-components/contract/connectors/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this page covers what
    django-ag-ui adds and how to configure it.

Install the extra the connections need:

```bash
pip install "django-ag-ui[connectors]"
```

## What you bring

The libraries hold the shape and the safety; the secrets and the rules are yours.

- **A model**: a subclass of `AbstractConnector` with your tenant relation, whose
  `connector_policy()` returns your `ConnectorPolicy` (`visible`, `can_write`,
  `new_connector`, `can_always_allow`). Personal and team connectors are a policy answer.
  It may also define `recheck_call`, asked [before each call](#in-a-run),
  `unavailable_reason`, [why a connector may not be used](#a-connector-that-may-not-be-used), and
  `can_always_allow_tool`, to
  [offer "Always allow" for reading tools only](#always-allow-for-reading-tools-only). Each method
  is sync: one written `async def` never counts as a yes.
- **A `CredentialStore`**: `get`, `save` and `revoke` a user's credential for a
  connector, and `revoke_all` of a removed connector's. `user` is `None` for a connector's
  shared credential. Nothing ships, not even a development one.
- **An `AuthorizationFlow`**: `begin(request, connector)` returns the URL to send the user
  to, or `None` when the credential is a form field (a pasted token);
  `complete(request, connector)` returns the credential from the callback (or the form).

Hand the three to the mount as a `ConnectorMount`:

```python
from django_ag_ui import AGUIServer
from django_ag_ui.connectors import ConnectorMount

agent = AGUIServer(
    registry,
    connectors=ConnectorMount(
        policy=Connector.connector_policy(),
        store=EncryptedCredentialStore(),
        flow=McpOAuthFlow(),
    ),
    connector_editor=True,
)
```

`django_ag_ui.connectors` imports a model, so import it where the app registry is ready
(your `urls.py`), as you would `django_spec_agents.connectors`.

## In a run

Every run resolves the caller's enabled connectors when it starts (off the event loop,
so the policy may query the database) and offers each one's allowed, approved tools as
`<prefix>__<tool>`, after the MCP bridge. The names the run already offers are claimed
first: the registry's, the bridge's, the specs', the agent's own toolsets', the client's
tools, `read_attachment` and `render_a2ui`; a connector tool of the same name is left out.

**Every connector call asks.** Each call ends the run on an approval interrupt unless the
tool is always allowed and both the policy's `can_write` and `can_always_allow` (or
[`can_always_allow_tool`](#always-allow-for-reading-tools-only)) admit the caller for that
connector. A member who may use but not edit a team connector is asked on
every call, whatever an editor always-allowed. Only the person approves: an approval
reviewer's or a routine's answer is refused.

**Asked again before each call.** Building a run reads your policy's `visible` once. Just
before each connector call the row is read again, and the policy and the store are asked
again. A connector turned off, removed, hidden from the caller or signed out of since the
run began refuses the call, and its server is sent nothing; an always-allow taken back
asks for approval. For the policy that is one `visible` a call, then `can_write` and
`can_always_allow` where the tool is always allowed, so a `visible` that queries makes
those queries on every call. A method that raises here refuses the call.

A policy may answer this in one method, `recheck_call(request, connector, tool_name)`,
returning a `django_spec_agents.connectors.ConnectorCallAnswer`: `GO` (a stored
always-allow stands), `ASK` (a person approves this call) or `REFUSE`. The run asks it in
place of those three, with the server's own tool name. It is sync, off the event loop, and
may query.

**Where a call came from.** A connector tool's `TOOL_CALL_START` and its approval
interrupt carry the connector under the `connector` metadata key
(`django_ag_ui.connectors.CONNECTOR_FIELD`):

```json
{"type": "TOOL_CALL_START", "toolCallId": "c1", "toolCallName": "linear__search",
 "metadata": {"connector": {"id": "7", "name": "Linear", "host": "mcp.linear.app",
                            "editable": true, "sharedCredential": false,
                            "canAlwaysAllow": false}}}
```

The interrupt in `RUN_FINISHED`'s outcome carries the same object in its `metadata`, so
an approval card can say whose server is asking without a second lookup. A parked thread's
row in the thread list carries it too ([Detached runs](detached-runs.md)). `editable` is
the caller's `can_write` for that connector: "your connector" only when it is true, a
shared connector otherwise, whose card offers no "Always allow". `sharedCredential` says
the call connects with the connector's one credential rather than the caller's.

`canAlwaysAllow` is about the call's own tool: whether the caller may always allow it, so a
card offers "Always allow" only where the save would be taken. It is `false` for a caller
`can_write` refuses, and otherwise the policy's `can_always_allow`, asked with the server's
own tool name (`search`, not `linear__search`), or its
[`can_always_allow_tool`](#always-allow-for-reading-tools-only), asked with the tool as its server
lists it in this run. A run asks once for each tool it offers from a
connector the caller may edit, before the model first sees the tools and off the event loop,
so a policy that queries per tool makes that many queries. A widget's own requests stamp no call
and do not ask for it. If the policy raises, the error is
[logged](#what-a-failure-leaves-on-record) and the key is left out. Calls
streamed by an earlier version have no key either; read a missing key as unknown, and the save
still decides.

**When connectors change.** The page refetches its list on the `ag_ui.connectors_changed`
CUSTOM event (`CONNECTORS_CHANGED_EVENT_NAME`), `{"id", "name"}`. No tool this package
offers writes a connector, and a save does not announce itself, so a tool of yours that
writes one during a run calls `announce_connector_changed(connector)` from the thread that
writes, inside the write's transaction. The event streams once the write commits, and not at
all if it rolls back; outside a run the call does nothing. For a delete, call it first, since
`delete()` clears the primary key the event carries:

```python
from django.db import transaction
from django_ag_ui.connectors import announce_connector_changed


def rename_connector(connector: MyConnector, name: str) -> None:
    with transaction.atomic():
        connector.name = name
        connector.save(update_fields=["name", "updated_at"])
        announce_connector_changed(connector)


def remove_connector(connector: MyConnector) -> None:
    with transaction.atomic():
        announce_connector_changed(connector)
        connector.delete()
```

An async tool runs these through `sync_to_async(..., thread_sensitive=True)`.

**When a connector needs Connect.** A connector that left the run for want of the caller's
credential (a per-member connector they never connected, or a shared one whose keyless
connection failed) offers no tools, so no call names it. The run says so once, after
`RUN_STARTED` and before `RUN_FINISHED`, with the `ag_ui.connectors_need_connect` CUSTOM
event (`CONNECTORS_NEED_CONNECT_EVENT_NAME`), each entry the `connector` object above
without `canAlwaysAllow`:

```json
{"type": "CUSTOM", "name": "ag_ui.connectors_need_connect",
 "value": {"connectors": [{"id": "7", "name": "Linear", "host": "mcp.linear.app",
                           "editable": true, "sharedCredential": false}]}}
```

A connector that could not be reached, or whose stored credential could not be read, is
not named: Connect would not help. Every mount with `connectors=` sends it, `views=True` or
not. It is never stored with the thread, though a reattach through `events/` during the run
may replay it.

**A connector's view.** With `ConnectorMount(views=True)`, a connector tool whose approved
snapshot names a `ui://` view renders it as an MCP App, as the bridge's tools do. The
`mcp-apps` ACTIVITY_SNAPSHOT of such a call carries the `connector` object above and
`connectDomains`, the origins `view_connect_domains(request, connector)` returns for the
view's sandbox (none by default). The page reads the view back through the mount's
`mcp-apps/` route, which serves only `resources/read` of the URI the connector's approved
snapshot names, for a connector the caller still sees and has enabled, connecting as the
caller within the connector's `view_timeout`. A caller with no credential gets `-32001`, so
the frame can say "Connect Linear"; [MCP Apps](mcp-apps.md#a-connectors-view) has the rest.
Views are off by default: a connector tool's view is never read without `views=True`.

## Always allow for reading tools only

`can_always_allow` is given a tool's name, which does not say what the tool does. To decide by the
tool itself, add `can_always_allow_tool` to your policy:

```python
class MyPolicy:
    ...  # visible, can_write and new_connector

    def can_always_allow(self, request, connector, tool_name):
        return False

    def can_always_allow_tool(self, request, connector, tool):
        return tool.read_only is True
```

`tool` is a `django_spec_agents.connectors.ApprovedTool`. The method is asked in place of
`can_always_allow`, which the policy still defines, and after `can_write`. It admits a tool only by
answering `True` itself. `read_only` is the server's own claim, its `readOnlyHint`; it is `None` for
an approval that recorded none, so test `is True`.

Which tool the method is given depends on who asks:

| Asked for | `tool` is |
| --- | --- |
| `canAlwaysAllow` in [the test](#the-editor) and on a run's call | the tool as the server lists it now, approved before or not |
| A `PUT` that always allows a tool anew, or sends it with `viewUri` | the tool as the server lists it during the save |
| A `PUT` that sends a stored always-allow back without `viewUri` | the stored entry, and the server is not called for it |
| A run, when it starts and, in a policy without `recheck_call`, before each call | the stored entry; a tool with none asks |

So a first review offers *Always allow* for a reading tool before anything is approved, and a tool
that was approved as reading and now writes is no longer offered it. A tool that begins to write
between the test and the save is refused by the save.

A refusal is a `403` on `tools` and nothing of the `PUT` is stored. That includes an always-allow
stored before you added the method: a tool it no longer admits asks in a run, and a `PUT` that sends
it back with `alwaysAllowed: true` is refused, also where the person only meant to change another
tool. They send it with `alwaysAllowed: false` once.

## A connector that may not be used

A policy may say in words why a connector the caller sees cannot be used, a plan that has
ended for one, by defining `unavailable_reason(request, connector)`, which returns the text or
`None`. An empty string is a reason too. It is sync, off the event loop, and may query, and it
is never asked about a connector the caller cannot see. It must not raise: a list then answers `500`, and
so does a write that is already saved. Catch your own failure, and return a text or `None`.

- Both lists, and the answer to every editor write, carry the text as `unavailableReason`. A
  connector with no reason has no such key. It is served as written, so put nothing in it that
  a member may not read.
- `POST connectors/<id>/test/`, `GET` and `POST connectors/<id>/authorize/`, a `PATCH` that
  turns the connector on, and a `PUT` that would list the server's tools answer `409`
  `{"error": "<the reason>"}`. The server is sent nothing and nothing is saved.
- A `PUT` would list the server when it [adds an always-allow](#the-editor), or when any of its
  tools carries `viewUri`, `null` included, or `"appOnly": true`. It is refused whole, also where
  it only takes tools away or renames: send such a save without those two keys.
- The checks on the body come first. A policy with
  [`can_always_allow_tool`](#always-allow-for-reading-tools-only) is asked after the server is
  listed, so there the `409` comes before its `403`. Without that method, `can_always_allow` is asked about every tool sent with
  `alwaysAllowed: true`, one already always allowed too, so a refusal is a `403` on `tools` in place
  of the `409`, also where the `PUT` only drops another tool: send the refused one as
  `alwaysAllowed: false` to take that away.
- Removing it, turning it off, signing out and any other `PUT` that passes those checks are not
  refused, so tools and always-allows can still be taken away. `callback/` does not ask, so a
  sign-in already under way completes.
- A run leaves it out, as it does a disabled one, and a reason given during a run refuses the
  next call to it. Neither tells the model the text.
- Reading a view of it, or a view calling its tool, answers
  `This connector cannot be used right now.`, never the reason, and the server is sent nothing.

## The editor

With `connector_editor=True` the mount serves the editor at `connectors/`. It lists and
touches only the connectors the caller sees **and** `can_write` admits; any other `<id>`
is a `404`. Errors are `{"error": ...}`, with `"field"` naming the key that broke a rule.

| Request | Answer |
| --- | --- |
| `GET connectors/` | `{"connectors": [entry, ...]}` |
| `POST connectors/` `{"name", "url", "sharedCredential"?}` | the new entry, `201`; a refused URL is `400` on `url`, a refused scope `403` |
| `PUT connectors/<id>/` `{"name", "tools": [...]}` | the entry; records the reviewed tools |
| `PATCH connectors/<id>/` `{"enabled": bool}` | the entry; off keeps the sign-in and the tool choices |
| `DELETE connectors/<id>/` | `204`; revokes every credential it holds (each member's and the shared one), then deletes |
| `POST connectors/<id>/test/` | the server's tools against the approved snapshot |

A `PUT` leaves `enabled` alone: only a `PATCH` turns a connector off or on. A `PUT` or `PATCH`
on a connector that was removed while the request ran is a `404`, unless the request fails before
it saves: a `PUT` that has to list the server's tools and cannot answers with that error.

A create records the signed-in user in the connector's `created_by`, before `can_write` is
asked, unless your `new_connector` already set one. It is left empty for an anonymous create,
and for a caller your `get_user` returns that is not a saved instance of your user model. It is for
your own code: no answer carries it. Connectors added before 0.128.0 stay empty.

An entry is:

```json
{"id": "7", "name": "Linear", "url": "https://mcp.linear.app/mcp", "host": "mcp.linear.app",
 "enabled": true, "sharedCredential": false, "authorized": true, "allowedTools": ["search"],
 "approvedTools": [{"name": "search", "schemaHash": "9f2c...", "appOnly": false}],
 "alwaysAllowedTools": []}
```

`authorized` says whether the store holds a credential for the caller (or the shared one);
the credential never leaves the store. Removing a connector calls django-spec-agents'
`delete_connector`, so your store's `revoke_all` forgets every member's credential and the
shared one before the row goes.

**A URL cannot change.** A `PUT` whose `url` differs from the stored one is a `400` on
`url`: stored credentials were issued for that server, and a new URL would send them
somewhere else. To point a connector at another URL, remove it and add it again; the
connectors panel offers exactly that.

**Neither can a shared credential.** `sharedCredential` (default `false`) is set at create:
your `can_write` sees it on the unsaved connector, so a host that forbids shared keys
refuses the create with a `403`. A `PUT` that differs from what the list sent is a `400` on `sharedCredential`,
because the stored credentials belong to the old scope; remove and add again.

**The test** connects as the caller, through the connector's URL policy and within its call
deadline, and lists the tools a model would see, then, apart, the tools only the server's
views may call. On a connector that is not shared, a caller the store holds no credential
for gets `409` with `"status": "needs_sign_in"`, and the server is not called, as for a run
or a view. A shared connector with no credential is tested without one. The test turns
nothing on:

```json
{"tools": [{"name": "search", "description": "...", "inputSchema": {...},
            "schemaHash": "9f2c...", "status": "approved", "allowed": true,
            "alwaysAllowed": false, "canAlwaysAllow": true,
            "viewUri": "ui://linear/search", "viewChanged": false}],
 "appTools": [{"name": "move_card", "status": "new", "allowed": false,
               "canAlwaysAllow": false, "viewUri": "ui://linear/board", ...}],
 "removed": ["archive"]}
```

`status` is `approved` (in the snapshot as listed), `changed` (in the snapshot under another
hash) or `new`; `removed` names approved tools the server no longer lists. `viewUri` is the
`ui://` view the server declares for the tool, or `null`; `viewChanged` is `true` when the
tool is `approved` but the server now names another view than the one approved, so a
review can show it before the view is served. `alwaysAllowed` is `false` once a tool's
always-allow has ended: the server said the tool only reads when it was approved
(`readOnlyHint`), and no longer says so. A run then asks before each call. An approval that
recorded no such hint, or a tool that never only read, has nothing to end. `appTools` are the tools whose
`_meta.ui.visibility` names the app and not the model ("Used by this connector's view"):
the same row, never offered to a model, `canAlwaysAllow` always `false`, and off until
allowed, as every new tool is. A URL the policy refuses at connect time is
`422` with `"status": "refused"` and the reason; a server that does not answer is `502`
with `"status": "unreachable"` and no detail; a credential the store cannot read, or one
that fails to refresh, is `409` with `"status": "needs_sign_in"`: sign in again.

A `502` is logged as an error on the `django_ag_ui.connectors` logger, with the connector's
id, the class names of the exception, its causes and a group's members, and the HTTP status
of the call that failed, when the server answered it with an error: `(HTTP 401)`. A server that
refuses the older SSE transport's stream (a URL ending in `/sse`) logs no status. It carries no
message and no traceback, since either can quote a URL that holds a key.

**Recording a review.** A `PUT` takes every tool the user reviewed as
`{"name", "schemaHash", "allowed", "alwaysAllowed"}` and, to approve its view, the Test
row's `"viewUri"` (a string or `null`): `allowed` ones become the allow-list and
`alwaysAllowed` ones the stored always-allow answer. An `alwaysAllowed` tool the policy's
`can_always_allow` or [`can_always_allow_tool`](#always-allow-for-reading-tools-only) refuses is a
`403` on `tools`. A `viewUri` that is neither a string nor
`null` is a `400` on `tools`. A tool left out of the review leaves the run.
An `appTools` row is sent back with `"appOnly": true` and its `viewUri`; `appOnly` is a
boolean, and an `appOnly` tool with `alwaysAllowed` is a `400` on `tools`.

The snapshot is the server's, not the browser's, and a view is approved only when the editor
sends it back. A tool sent with neither `viewUri` nor `appOnly` is recorded with the
`schemaHash` sent. When it is held under the same name and `schemaHash` it keeps the view, the
audience and the read-only hint held; else it has none. That is the shape of the panel's
"Always allow" save, so it approves no view and never demotes an approved app-only tool.

A `PUT` where any tool carries `viewUri` lists the server again, as the test does, and a tool
that carries it is approved as listed now, its view and its read-only hint included, only when
its `schemaHash` and `viewUri` both equal the listing's. It is a `409` on `tools` when the tool
is no longer listed (test again), or when it is listed under another `schemaHash` or another
view than the one reviewed (test again and review what changed). A tool marked `appOnly` is
approved the same way: the listing is read again, and the entry stored is the server's
snapshot, never the client's `schemaHash` or `viewUri`; it is a `409` unless the tool is still
app-only with the hash and view reviewed, and a tool echoed without `appOnly` that is now
app-only is a `409` too.

**A new always-allow records what the server says now.** A `PUT` that always allows a tool the
connector does not always allow yet under that `schemaHash` lists the server again too, with or
without a `viewUri`, and stores the tool's read-only hint as listed: that hint is what can end
the always-allow later. It is a `409` on `tools` when the server no longer lists the tool, or
lists it under another `schemaHash` or audience. Of the tools sent without `viewUri`, only the
newly allowed one gets a new hint: another whose always-allow has ended still asks. A `PUT` with
no `viewUri`, no `appOnly` and no new always-allow does not call the server.

The server is listed as the person saving. Where `credential_holder()` answers `AGENT`, a run can
be signed in as the agent while that person is not, and their *Always allow* is then a `409` with
`needs_sign_in` until they sign in too.

**An always-allow that ended is still stored**, so sending the tool back with `alwaysAllowed`
alone looks like any other save and does not renew it. A client marks the tool the person just
ticked with `"newAlwaysAllow": true`: that tool, and no other, is recorded as a new always-allow,
with the server listed again. `newAlwaysAllow` is a boolean, and `true` on a tool without
`alwaysAllowed` is a `400` on `tools`. The approval card of agents-web-components 0.82.0 and
older does not send it, so there the tool goes on asking until it is saved from the tools screen,
whose `PUT` carries `viewUri`. **Any save of that screen renews**: a tool sent with both `viewUri`
and `alwaysAllowed` gets the hint listed now, also where the person came to change another tool.
The answer does not say so, and that includes a tool the server stopped calling read-only between
the Test and the save: it goes on running without asking, unless the policy's
[`can_always_allow_tool`](#always-allow-for-reading-tools-only) refuses a tool that writes.

When the server cannot be listed, the save fails as the test does (`409` `needs_sign_in`, `422`
`refused`, `502` `unreachable`), within the connector's call deadline. Nothing is saved when
any check fails, so no always-allow is stored on a hint nobody read. A `PUT` is also a `409` on
`tools` when the connector's stored tools are not the ones it read when it began, so a slow save
never undoes a revoke made meanwhile: read the connector again and send the review anew.

The editor's writes are CSRF-checked unless the mount passes `csrf_exempt=True`, and must
be `application/json` (else `415`).

## Authorizing

`connectors/<id>/authorize/` and `connectors/<id>/callback/` mount with `connectors=`, for
any connector the caller **sees**: a member authorizes a team connector they cannot edit,
and the credential saved is theirs. On a connector with a shared credential the credential
is the connector's, saved under `user=None`, and only a caller `can_write` admits may
connect or sign it out: anyone else is a `403` on each step.

**Shared is what `credential_holder()` says.** It answers `SHARED` when `shared_credential` is
set, and a model that overrides it decides for itself. The check above, the `sharedCredential` in
both lists and in a call's `metadata`, and the value a `PUT` may echo all follow the method, so
they agree with where the credential is kept.

- `GET authorize/` redirects to `flow.begin(...)`. When `begin` returns `None` it is a `400`
  saying to post the credential.
- `POST authorize/` hands the request to `flow.complete(...)` and saves what it returns:
  `{"id", "authorized": true}`. It is CSRF-checked like the editor.
- `DELETE authorize/` signs out: it revokes the caller's credential (or the shared one) and
  answers `204`, deleting nothing else. It is CSRF-checked like the editor.
- `GET callback/` is where your flow's redirect lands: it calls `flow.complete(...)`, saves
  the credential and answers a page that posts
  `{"type": "ag_ui.connector_authorized", "id", "ok"}`, then closes. A failed `complete`
  answers `ok: false` with no detail. Checking the OAuth `state` is the flow's job.

The connectors panel opens `authorize/` in a popup and waits for that message. The page posts
the same message two ways, so a client that listens to both can get it twice:

| Sent | Reaches |
| --- | --- |
| `window.opener.postMessage`, to one origin and never `"*"` | the page that opened the popup, when it is on that origin and the browser kept the link between the two windows |
| a `BroadcastChannel` named `ag_ui.connector_authorized`, the message's `type` | every open page of the callback's own origin, whatever headers it sends |

**A channel message is a hint.** Any script of that origin can post on the channel, so read the
list again before you show a connector as connected.

`authorize/` and `callback/` answer `Cross-Origin-Opener-Policy: unsafe-none`, and Django's
`SecurityMiddleware` leaves it. The `same-origin` it sets elsewhere would cut the popup from the
page that opened it. The page that opens the popup sends its own header, and Django's default
there cuts the link too: on one origin the channel still arrives.

**The popup carries the session, not a header.** The panel opens `authorize/`, and the
provider redirects to `callback/`, as top-level navigations: the browser sends cookies and
no `Authorization` header. Both routes run the mount's own `require_authenticated` and
`get_user`, so an app that authenticates the agent endpoint by header alone answers `401`
there and Connect never finishes. `POST authorize/` and `DELETE authorize/` are fetches
that do carry the header. Have `get_user` try the header first and fall back to the session
only on those two routes, when the header gave no user:

```python
def get_user(request):
    user = token_user(request)
    if user is None and request.path.endswith(("/authorize/", "/callback/")):
        return request.user if request.user.is_authenticated else None
    return user


agent = AGUIServer(registry, connectors=ConnectorMount(...), get_user=get_user)
```

`token_user` is your header check; `request.user` is the session's, set by
`AuthenticationMiddleware`. The editor and the list stay on the header.

The origin is `ConnectorMount(callback_origin=)` when you set it, else the callback
request's own: `request.scheme` and `request.get_host()`. When the page that opened the
popup is on another origin, the browser drops the message to the opener. That happens
behind a dev proxy that rewrites the `Host` header (vite's `changeOrigin: true`) and behind
TLS termination without `SECURE_PROXY_SSL_HEADER`. Name the origin the browser sees:

```python
ConnectorMount(policy, store, flow, callback_origin="https://app.example")
```

It is one origin, `http` or `https` with a host and an optional valid port: `"*"`, a path, a
query, a fragment or user info is refused with `ImproperlyConfigured` when the mount is
built. Without it, set `USE_X_FORWARDED_HOST` or `SECURE_PROXY_SSL_HEADER` behind a proxy.

### A page and an API on different origins

When the page is on `https://app.example` and the agent on `https://api.example`, the channel
never reaches the page: it stays on the callback's origin. Only the message to the opener can,
and it needs both of these:

- `ConnectorMount(callback_origin="https://app.example")`, the **page's** origin.
- The page's own response sends `Cross-Origin-Opener-Policy: same-origin-allow-popups` (or
  `unsafe-none`). In a Django project that serves the page, that is
  `SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"`.

A provider whose sign-in page sends `same-origin` cuts the link whatever you set. Then, or
without either setting, the credential is still saved, but the panel shows it only when it reads
the list again: when it sees the popup closed, or when the page gets the focus back. A popup cut
from its page looks closed at once, so there it is the focus.

## What a failure leaves on record

An error raised while a connector is read or signed in can quote a URL that holds a key, so
this package records what kind of error it was and where it was raised, never its message or
its traceback. Each is an `ERROR` on the `django_ag_ui.connectors` logger:

| what failed | logged |
| --- | --- |
| `callback/` | `Connector <id> callback failed: <error>.` |
| reading or refreshing a credential, for the list, the editor or its test | `The credential of connector <id> could not be read: <error>.` |
| `view_connect_domains`, in a run | `The view domains of connector <id> could not be read: <error>.` |
| `can_always_allow` or `can_always_allow_tool`, for a call's `canAlwaysAllow` | `Whether <tool> of connector <name> may be always allowed could not be read: <error>.` |

`<error>` is the class names of the exception, its causes and a group's members, then the file
and line the exception itself was raised at, which can be inside a library your code calls:

```text
Connector 4 callback failed: RuntimeError, ValueError (raised at /srv/app/flows.py:41).
```

To see a message, catch the error in your own `AuthorizationFlow`, `CredentialStore` or
policy or callable, and log there what you know is safe.

The [MCP Apps route](mcp-apps.md#authorisation) puts the same `<error>` in its audit
record. The record the connector's toolset adds for a view's tool call is
`django-spec-agents`' own, and so is what it logs for a connector that leaves a run: both can
still hold the message.

## Members: the read-only list

`GET connectors/available/` mounts with `connectors=` alone, as `authorize/` does, so a
host that sets connectors up itself (`connector_editor=False`) still lets members connect
and sign out. It lists every connector the policy's `visible` returns, disabled ones too:

```json
{"connectors": [
  {"id": "7", "name": "Linear", "host": "mcp.linear.app", "enabled": true,
   "editable": false, "sharedCredential": false, "authorized": false,
   "tools": ["search", "get_issue"], "appTools": []}
]}
```

A row the caller's `can_write` admits is the editor's entry with `"editable": true`. A
read-only row carries no `url` (a pasted URL can hold a key in its query string), nothing
to review, `tools`: the names an editor allowed that are in the approved snapshot (a
run may offer fewer), and `appTools`: the allowed, approved names only a view may call,
never mixed into `tools`. `authorized` reads the caller's credential, or the shared one. The
editor's `GET connectors/` is unchanged: it lists only what `can_write` admits.
