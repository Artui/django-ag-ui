# Answers

An **answer** is a one-click explanation of one thing in your app: "explain this event",
"summarise this invoice". The user never types a prompt. The server owns the prompt, the
tools and the context; the client names a skill and a subject id, and gets back either the
answer already stored for it or a new run's AG-UI event stream.

!!! info "The contract"
    The wire shape is the web component's [answers contract](https://artui.github.io/agents-web-components/contract/answers/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this page covers what
    django-ag-ui adds and how to configure it.

`AnswersServer` is a separate mount, beside your chat endpoint, not a mode of it:

```python
from django.urls import path
from django_spec_agents import ScopedConversationStore

from django_ag_ui import AnswersServer, AnswerSkill, AnswerSubject


def event_subject(request, subject_id):
    event = Event.objects.visible_to(request.user).filter(pk=subject_id).first()
    if event is None:
        return None
    return AnswerSubject(event.title, event.updated_at.isoformat(), context=event.notes)


answers = AnswersServer(
    read_only_registry,
    skills=[AnswerSkill("explain-event", "Explain event {label}.", event_subject)],
    conversation_store=ScopedConversationStore(store, scope="answers"),
    run_store=run_store,
    read_only_tools=["lookup_event"],
)

urlpatterns = [path("answers/", answers.urls)]
```

!!! warning "Scope the chat mount's store too"
    Where an `AGUIServer` keeps its threads in the same `store`, give it a scope of its own:
    `conversation_store=ScopedConversationStore(store, scope="chat")`. On the bare `store`, its
    `threads/` lists the person's own answers with their title and preview, opens them, and never
    asks `subject`, whatever scope the answers mount has.

    A scope hides the threads the chat mount already stored without one: they stay in the store,
    and the mount no longer lists or opens them.

## The skill and its subject

`AnswerSkill(name, prompt, subject)` serves `answers/<name>/`. `subject(request,
subject_id)` runs off the event loop and returns an `AnswerSubject(label, version,
context=None)`, or `None`:

- **`None` answers 404**, on GET and POST alike. It is your permission check: return
  `None` for anything the caller may not see.
- **`label`** replaces `{label}` in the prompt. The prompt takes your canonical label,
  never the string the client sent.
- **`version`** is resolved on the server, from your data. A changed version is a new
  answer; the client never sends one.
- **`context`**, when given, reaches the model as fenced untrusted context, the channel a
  chat run's client context takes (`RUN_CONTEXT`), never as instructions.

## The routes

The mount serves only these, and no free-form endpoint: there is no `""` POST,
`resume/` or `fork/`, so a client never sends a `RunAgentInput`, and with it no tools,
messages, state or context.

- **`GET answers/<skill>/?subject=<id>`** answers `200 {"thread_id", "status", "text",
  "run_id", "message_id", "generated_at", "degraded", "can_regenerate"}` for the current
  answer, or 404. `status` is `"done"` or `"running"`:
    - **`"done"`**: `text` is the last assistant message and `message_id` that message's
      id; `run_id` is the run that produced it, and `generated_at` when that run stored it.
    - **`"running"`**: `text` is `""`, `message_id` and `generated_at` are `null`, and
      `run_id` is the run in progress.

    An answer is `"done"` from the moment its run stores it, so a GET sent when a followed
    run's response closes carries the answer, its date and `degraded`.

    `degraded` is true for an answer a [failed tool call](#degraded-answers) shaped, per-principal
    or shared, and false otherwise. `can_regenerate` says whether this reader may send
    `regenerate: true`. Each run stores these with its answer, so they outlive the run
    log; `run_id` and `generated_at` are `null` only for an answer stored without them.
- **`POST answers/<skill>/`** with `{"subject": "<id>", "regenerate": false}` answers the
  stored answer, as the GET does, when it is current. Otherwise it streams a new run's
  AG-UI events. While the answer runs, a POST answers 409 with its `thread_id`. For a moment
  after a run stores its answer it still holds the thread: a plain POST then answers the
  stored answer, and one with `regenerate: true` still answers 409.
- **`GET answers/<skill>/events/?subject=<id>&after=<n>`** follows the subject's current
  run, replayed then tailed, as an `AGUIServer`'s
  [`threads/<id>/events/`](detached-runs.md) does. It runs the same `subject` check and key
  derivation as the GET, and answers 404 when there is no run. It serves per-principal and
  shared answers alike.
- **`POST answers/<skill>/cancel/`** is mounted only with `detach=True`, and cancels the
  answer's run. See [Detached answers](#detached-answers).
- **`GET threads/<thread_id>/events/`** is mounted only with `thread_events=True`. It
  follows a per-principal answer's run by its thread id, and never serves a shared answer.

    !!! warning "It checks the owner only"
        This route does not run the skill's `subject`. A person who may no longer see the
        subject can still replay the answer they were given about it, with its prompt and
        the results of its tool calls, for as long as the run's log is kept. Leave it off
        and follow the run through `answers/<skill>/events/?subject=<id>`, which asks
        `subject` on every request.

!!! note "A chat mount serves no answer"
    An `AGUIServer` may share its `run_store=` with this mount. Its own `threads/<id>/events/`
    answers `404` for a thread id of [an answer's form](#the-key), whoever asks, so do not name a
    chat thread that way. Follow an answer here, through `answers/<skill>/events/?subject=<id>`.

`regenerate: true` runs the answer again under the same key. The stored answer stays
until the new run completes, and only a completed run replaces it: a regenerate that
fails, times out, is cancelled or, without [`detach=True`](#detached-answers), loses its client leaves the previous answer, which
every GET and plain POST keep serving with its own `run_id` and `generated_at`. Send
`regenerate: true` again to retry. An answer's first run that does not complete stores
nothing, so the answer stays 404; a partial is never served. While a regenerate runs,
`events/` replays only that run, never the answer it may replace. A skill's
`can_regenerate(request)` decides who may regenerate: when it returns false, the POST
answers 403 and the stored answer stays. Without one, a per-principal skill allows it.

## Which stores keep an answer

The mount pays for an answer once only if its `conversation_store=` still holds the answer after the
request that ran it.

| `conversation_store=` | Keeps the answer |
| --- | --- |
| `DefaultConversationStore` of `django_spec_agents.contrib.store`, or your own [`ModelConversationStore`][django_ag_ui.ModelConversationStore] | Yes, in the database. |
| Another store of yours | Yes, if its `save` writes to something that outlives the request. |
| `ScopedConversationStore(store, scope=...)` | As the `store` it wraps does. |
| [`DjangoSessionConversationStore`][django_ag_ui.DjangoSessionConversationStore] | Never. |
| [`NullConversationStore`][django_ag_ui.NullConversationStore] | Never, by design: use it to run the skill on every POST. |

An answer is stored while its response streams, and Django's `SessionMiddleware` has saved the session
before that. So on a `DjangoSessionConversationStore` every POST starts a new paid run, and
the GET after it answers 404.

Django's system checks warn of a mount on that store, or on a `ScopedConversationStore` over it, as
`django_ag_ui.W002`. It is a warning, never an error, and the mount still serves, but
`manage.py check --fail-level WARNING` fails on it. If you subclass the store so that it saves the
session itself, silence it. That silences it for every mount in the project:

```python title="settings.py"
SILENCED_SYSTEM_CHECKS = ["django_ag_ui.W002"]
```

`NullConversationStore` gets no warning: `conversation_store=` has no default here, so a mount has it only
where you asked for nothing to be kept.

## Detached answers

By default an answer's run lives inside its response: when the reader leaves, the run is
cancelled and nothing is stored, so the next reader pays for it again. With `detach=True`
the run finishes and its answer is stored, on a first run and on a regenerate, for
per-principal and [shared](#shared-answers) skills alike:

```python
answers = AnswersServer(
    read_only_registry,
    skills=[AnswerSkill("explain-event", "Explain event {label}.", event_subject)],
    conversation_store=ScopedConversationStore(store, scope="answers"),
    run_store=run_store,
    detach=True,
)
```

It needs [`RUN_TIMEOUT_SECONDS`](configuration.md#run_timeout_seconds), since a run nobody returns to needs an
end of its own; without it the mount is refused at construction (`ImproperlyConfigured`).
So is one whose `conversation_store=` is a `DjangoSessionConversationStore` or a
`NullConversationStore`: Django saves the session before the run ends, and the other keeps
nothing, so the answer would be paid for and lost. A store you wrap is not refused, but
[the check](#which-stores-keep-an-answer) still warns of a session store under a scope.
It also needs ASGI, as [any detached run](detached-runs.md#detach-a-run) does. A reader who
comes back finds the answer `"running"`, follows it through `events/`, or finds it `"done"`.

Closing the request no longer stops the run, so the mount serves a route that does.
**`POST answers/<skill>/cancel/`** with `{"subject": "<id>"}` runs the same authorization,
`subject` check and key derivation as the GET, and is checked by CSRF as the answer's POST
is. `throttle` does not apply to it. It answers:

| Status | When |
| --- | --- |
| `202 {"thread_id", "cancel_requested": true}` | The cancel is recorded. The run acts on it the next time it renews its lease, about every ten seconds, and then stores nothing, so a previous answer stays. A run that completes before that still stores its answer, so ask the GET how it ended. |
| `400` | The body names no `subject`. |
| `403` | The answer is shared and this reader may not cancel it. |
| `404` | The skill is unknown, `subject` refuses the reader, or the answer has no run in progress. A run that has stored its answer is no longer in progress. |

**How the stream ends.** The stream of a run that is cancelled, or that passes
`RUN_TIMEOUT_SECONDS`, ends with a `RUN_FINISHED` whose `outcome` is `{"type": "cancelled"}`,
for the reader who started it, one who follows it and one who replays it later. The text
before it is cut and is not stored, so do not show it as the answer. A run that completed ends
with `{"type": "success"}`.

**Who may cancel.** A person may always cancel the run of their own per-principal answer,
whatever `can_regenerate` says. A shared answer's run may have other readers waiting on it,
so only a reader whom the skill's `can_regenerate` admits may cancel it. A shared skill
without one refuses everyone, the reader who started the run included, and the run ends by
itself or at `RUN_TIMEOUT_SECONDS`.

## The key

An answer's thread id is derived on the server:

```text
"ans-" + sha256(json([owner_id, skill, revision, subject id, version]))[:40]
```

- **The owner** keeps two users off one thread id in the run store, the step log and the
  `events/` replay: answers are per user. Another user's GET is a 404, and their POST never
  waits on your run.
- **The revision** is a hash of the skill's prompt, its tool scope and the run's
  instructions: the skill's `tools=` names and `toolsets=` (each by its `id`, else its tool
  names), the mount's `instructions=` (or the `SYSTEM_PROMPT` setting, or the default it
  falls back to) and what `instructions_for_request` returned. Editing any of them makes
  every stored answer of that skill stale, so instructions that carry the date make a new
  answer each day.
- **JSON** keeps the fields apart: subject `1` at version `23` never meets subject `12` at
  version `3`.
- It is 44 characters with no `/`, so it fits a 255-character thread id behind any scope
  prefix. Each version is its own thread; older ones stay until you prune them.

## What a run can do

Every POST builds its run on the server: one user message from the prompt, no client
tools. The run sees only read-only tools: those whose `annotations.readOnlyHint` is true,
and the names in `read_only_tools=`. Anything that writes belongs in the full chat.

A selector carries the hint whether it is reached through `service_specs=` or
`mcp_server=`, so it needs no naming. Name a tool in `read_only_tools=` only when it
reads and its source declares nothing.

An answer run has no one to approve a call, so with `TOOL_GUARD` on:

- **Naming a tool the guard gates by name is refused at construction**: a registry
  `@tool(destructive=True)`, or a name in `REQUIRE_APPROVAL`, raises
  `ImproperlyConfigured`, unless `EXEMPT` names it.
- **Any other gated call fails at run time**: a tool whose definition declares a
  mutation, such as a `ServiceSpec` through `mcp_server=` (listed per user, per request),
  is only known when the run lists it, so its call returns a denied tool
  result ("An answer run cannot ask for approval, so this call did not run.") and the
  run goes on to answer without it. An answer run never waits on an approval.

Nor does it wait on a deferred result. A call whose tool raises `CallDeferred`, or whose
tool is external (its result would come from outside the run), returns the tool result
"An answer run cannot wait for a deferred result, so this call did not run." and the run
goes on to answer without it, so an answer run always completes or fails and never parks.
Both refusals count as [failed calls](#degraded-answers).

`throttle=` applies to every POST to `answers/<skill>/`, since each one may be a paid run; a
GET and a [cancel](#detached-answers) are never throttled.

### Tools per skill

Every skill on a mount sees the mount's read-only tools unless it says otherwise:

- **`AnswerSkill(tools=[...])`** names the only tools that skill's runs are offered. It
  narrows and never widens: a name must still pass the read-only filter above, so naming a
  tool that writes, or one the mount does not have, offers nothing. `tools=[]` offers no
  host tool at all. The run's own `get_client_context` tool, which carries the subject's
  `context`, is kept either way.
- **`AnswerSkill(toolsets=[...])`** adds toolsets offered to that skill's runs alone. Their
  tools pass the same read-only filter as the mount's, `read_only_tools=` names included,
  and `tools=`, when given, must name them too.

Both are part of the [key](#the-key): changing a skill's `tools=` names or its toolsets'
tools makes a new answer, as a changed prompt does.

```python
AnswerSkill("brief", "Summarise {label}.", event_subject, tools=["lookup_event"])
AnswerSkill("history", "Explain {label}.", event_subject, toolsets=[audit_trail_tools])
```

### The subject on a run's deps

A run's `ctx.deps.call_context["answer_subject"]` is the resolved
[`AnswerSubject`][django_ag_ui.AnswerSubject]: your `subject` callable's result, or on a
[shared](#shared-answers) skill the `shared_subject` result every reader shares. A tool can
read it to restrict itself to the answer's subject, for instance refusing a lookup of
another record. Set the subject's `id=` when a tool needs it to compare against.

The framework does not enforce this: nothing binds a tool's arguments to the subject, and
a tool that does not read it may read any record its user can. The restriction is your
tool's. A `deps_factory` whose deps have no `call_context` dict gets no entry.

## Host hooks

Three hooks take the per-request decisions a chat mount's hooks take, adapted to a run the
server builds:

- **`instructions_for_request(request)`** returns this run's instructions, in place of
  `instructions=`. It is called off the event loop on every GET, POST,
  `answers/<skill>/events/` and `answers/<skill>/cancel/` request, since its text is part of the key, so keep it cheap.
  A changed text is a new answer. The mount's `instructions=` stays in the key too, so
  changing it is also a new answer, though the run reads only the hook's text.
- **`deps_factory(request)`** returns the run's `ctx.deps`. The request it receives has
  the built `RunAgentInput` as its JSON body (camelCase, as a chat client sends it), so a
  chat mount's factory that reads the run input from the body works unchanged.
- **`before_run(request, skill, key, run_id)`** runs when a POST is about to start a run:
  after `throttle`, the `subject` check and the key, before the run starts. `key` is the answer's thread id and `run_id` the run's id. It runs off
  the event loop, must be a plain `def`, and refuses the run by returning a response,
  which the POST answers as it is; `None` lets the run start. It is not called when the
  POST answers a stored answer. Use it for a quota that keys on the answer or the run,
  which the throttle cannot see: the throttle runs first so that an unthrottled caller
  never reaches your `subject` callable.

On a [shared](#shared-answers) skill, `instructions_for_request` and `deps_factory` receive
the shared run's tool-facing request (the tool user, no session, cookies or
credentials), so every reader gets the same answer. `before_run` receives the reader's
request on both kinds of skill.

## What it refuses

- **`run_store=` and `conversation_store=` are required**: the first gives one run per
  answer (the 409) and the `events/` replay, the second holds the answer, if it is
  [one that keeps it](#which-stores-keep-an-answer).
- **Requests must be authenticated**: an answer belongs to its owner.
- **`connectors=`, `step_store=` and `firing_queue=` are refused at construction.**
  Every connector call asks the user's approval, which an answer run refuses, so every
  call would fail, and this mount has no `resume/` route to approve one. A step store exists to resume and fork runs,
  and this mount serves neither. A firing queue hands a run to a worker to start later,
  and an answer is started by its POST. The `events/` replay needs only the run store.

## Shared answers

A per-principal answer is paid for once per reader. A **shared** answer is stored once per
skill, subject and version, and read by every reader your `subject` admits. A skill is
shared when it has a `shared_subject`:

```python
def public_event_subject(subject_id):
    event = Event.objects.filter(pk=subject_id).first()
    if event is None:
        return None
    return AnswerSubject(
        event.title, event.updated_at.isoformat(), context=event.agenda, id=f"event:{event.pk}"
    )


answers = AnswersServer(
    read_only_registry,
    id="answers",
    skills=[
        AnswerSkill(
            "explain-event",
            "Explain event {label}.",
            subject=event_subject,
            shared_subject=public_event_subject,
            can_regenerate=lambda request: request.user.has_perm("board.change_event"),
        )
    ],
    conversation_store=store,
    run_store=run_store,
)
```

- **`subject(request, subject_id)` is the gate.** It runs under the reader on every GET,
  POST, `answers/<skill>/events/` and `answers/<skill>/cancel/` request. `None` answers 404, and nothing else of its
  result is used.
- **`shared_subject(subject_id)` is what everyone may be told.** It takes no request, so
  one reader's view of the subject never reaches another. Its `label`, `version` and
  `context` build the prompt and the key, and its `id`, the subject's canonical id, takes
  the client's string's place in the key. It must set `id`: a shared `AnswerSubject`
  without one answers 500 (`ImproperlyConfigured`). `None` answers 404.
- **The mount needs `id=`**, refused at construction without it (and with a `:` in it).
  The shared rows are owned by `shared:<mount id>`, or `shared:<mount id>:<pk>` with
  `shared_user`. Every store sees that owner: the answer, the run claim and the run log.
- **The conversation store must be scoped by owner.** `DjangoSessionConversationStore`
  keeps rows in the first reader's session, where no other reader finds them, and is
  refused at construction. A store you wrap (`ScopedConversationStore`) is not refused, but
  [the check](#which-stores-keep-an-answer) warns of a session store under it: scope it by
  owner, not by session.

### What a shared run's tools see

The run's tools see a fresh request: no session, no cookies, no auth headers, only the
host, scheme, path and method. Its `user`, and `ctx.deps.user`, is `AnonymousUser`. This
holds for every tool the run keeps, the `mcp_server=` bridge and `service_specs=` included.
Running as the reader is what would leak, so a tool that needs a user fails closed.

When your tools need one, pass `shared_user=`, a `callable(request) -> User` resolved per
request, so it may vary by tenant. Its account replaces `AnonymousUser` for every tool. It
answers 500 (`ImproperlyConfigured`) unless it is active, not staff, not a superuser and
has no usable password, so no person can sign in as it.

A shared run keeps only tools whose `annotations.readOnlyHint` is true. `read_only_tools=`
names do not reach it: that list is your assertion about per-principal runs only. So
registry `@tool`s, and toolset functions that declare no hint, never reach a shared run;
selectors reached through `service_specs=` or `mcp_server=` carry the hint. The run's own
`get_client_context` tool is kept by name, so a mount with a shared skill refuses a
registry, MCP or spec tool of that name, or a function toolset in the mount's or that
skill's `toolsets=` that offers one, at construction. A shared skill's `tools=` and
`toolsets=` narrow and add as on any skill, and keep this rule. A wrapped toolset is not inspected: do not name a host tool
`get_client_context`.

Spend follows `ctx.deps.user`: a per-user spend limit counts anonymous shared runs under
its `anonymous` scope, and `shared_user` runs under that account. The throttle applies per
reader on POST.

### Degraded answers

Every answer run that finishes is stored, so each version of each subject costs one run,
however many of its tool calls fail. A run that errors out, times out or is cancelled
serves no answer: whatever it streamed before it stopped is never served as done.
A tool call fails when it raised, the guard refused it, it deferred, or it returned an
error. Such an answer is kept, and every body for it carries `degraded: true`,
per-principal and shared alike, so a page that cares can show a note.

There is no automatic retry, since every retry would be another paid run. A degraded
answer stays until a new version or a changed prompt replaces it, or until a reader whom
`can_regenerate` admits regenerates it after you fix the cause. Without `can_regenerate`,
regenerate on a shared skill answers 403, and so does a [cancel](#detached-answers).

A degraded answer usually means a tool that fails under the shared identity. The audit
entry names it: move that data into `shared_subject`'s `context`, or turn on
`shared_user`.

### Accounting

Each shared run records one `AuditEvent` with `tool_name="answers.shared_run"`. Its
`arguments_repr` is JSON naming the `skill`, the canonical `subject_id`, the `key`, the
`reader` whose request triggered the run, `degraded` and the `failed_tools`. A run that
finished has `success=True`; one that errored, and so stored no answer, `success=False`. When
`deps_factory=` makes the run act as a named agent or as somebody else, the event's `chain` or
`impersonated` [says so](concepts.md#whom-a-record-names). Older
versions stay until a prune, as per-principal answers do.

### The residual risk

A prompt injection in the subject's own content persists for every reader of that
version. It is bounded:

- the context reaches the model fenced as untrusted;
- no tool writes;
- reads are anonymous, or limited to the service account;
- the web component's markdown renderer drops images, so an answer cannot beacon its readers, but
  links remain.

`can_regenerate` lets you clear a bad answer, and a new version replaces it.
