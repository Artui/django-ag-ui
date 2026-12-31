# Durable step persistence

A normal run persists its **message history** when it finishes (see the
[conversation store](configuration.md#conversation_store)). That says nothing
about a run that died *mid-tool*: did the side effect land? And it offers no
safe point to resume or fork from.

[`pydantic-ai-harness`](https://github.com/pydantic/pydantic-ai-harness)'s
**`StepPersistence`** capability records the finer grain — an append-only event
log, a **tool-effect ledger** keyed on `(run_id, tool_call_id)`, and a
**continuable snapshot** at every provider-valid boundary. django-ag-ui backs it
with a durable, **owner-scoped** Django store so a run's lineage survives a
process restart and one user can never read another's runs.

## Install

```bash
pip install "django-ag-ui[harness]"
```

The `[harness]` extra pulls `pydantic-ai-harness`, and nothing else: the
[CodeMode](code-mode.md) sandbox lives behind its own `[code-mode]` extra, so a
project keeping a ledger does not install a code sandbox to do it. The core
install stays `django` + `pydantic-ai-slim` — the harness is lazy, only imported
when a `step_store` is configured.

Add the reference store app and migrate its tables (the same app the reference
conversation store uses):

```python
# settings.py
INSTALLED_APPS = [
    # ...
    "django_spec_agents.contrib.store",
]
```

```bash
python manage.py migrate
```

## Wire it in

`step_store` is a **factory** — a `request -> StepStore` callable, *not* a shared
store instance. The harness step-store protocol's methods carry no request, so
the store binds one and is built fresh per run. `DefaultStepStore`'s constructor
*is* that factory, so pass the class itself:

```python
# urls.py
from django.urls import path

from django_ag_ui import AGUIServer
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore

from myproject.agent import registry

agent = AGUIServer(
    registry,
    step_store=DefaultStepStore,
    csrf_exempt=False,  # cookie-authenticated deployment
)

urlpatterns = [path("agent/", agent.urls)]
```

Every run now attaches a `StepPersistence` capability keyed on the AG-UI
`run_id`, recording a run / event / snapshot / tool-effect ledger through the
store. This is a dedicated argument rather than one of the
[`capabilities`](configuration.md#capabilities), because the endpoint needs the
store outside a run too: to list a user's runs, and to load the one a request
resumes or forks before the new run starts. A capability only exists inside a run.

## Owner scoping and anonymous runs

Every row is filtered by the resolved **owner** — the authenticated user's pk, or
an `anon:<session_key>` bucket under
[`allow_anonymous=`](configuration.md#allow_anonymous). The harness records carry
no owner; this store adds it, so `latest_snapshot(run_id=…)` for one user never
returns another user's snapshot even if the `run_id` is guessed — the `run_id`
is not a secret, the owner is the boundary.

An anonymous request with `allow_anonymous=False` has no durable identity, so the
store **degrades instead of crashing**: writes no-op and reads return empty (the
run still streams, it just isn't recorded — the capability's hooks fire mid-run,
so a hard refusal would abort it). The endpoint's `require_authenticated` default
already keeps that case off the table; if you waive it, supply a `get_user` hook
or build the store with `allow_anonymous=True` whenever you want it to persist.

## Classifying a crash

The capability records each tool call's status automatically — `started` before
it runs, then `completed` or `failed` — so no tool changes are needed to answer
"did it finish?". A call still `started` (no terminal record) after a restart is
the `unknown_after_crash` signal: its external side effect may or may not have
landed. The harness helper `list_unresolved_tool_effects(run_id=…)` surfaces
exactly those rows.

To make replay decisions sharper, a tool that writes external state can enrich
its ledger row with an `idempotency_key` / `effect_summary` via the harness
`annotate_tool_effect(store, ctx, …)` helper (given a handle to the store), so an
orchestrator inspecting the unresolved rows can tell whether re-running is safe.

## Bring your own store

`DefaultStepStore` is the batteries-included Django backend. Any
`request -> StepStore` callable works — implement the harness `StepStore`
protocol (ten async methods) over whatever backend you like and pass a factory:

```python
agent = AGUIServer(registry, step_store=lambda request: MyStepStore(request))
```

## Resume and fork

!!! info "The contract"
    The wire shape is the web component's [runs contract](https://artui.github.io/agents-web-components/contract/runs/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

Configuring a `step_store` also mounts three owner-scoped endpoints:

- `GET runs/` — what may be resumed
- `POST resume/<run_id>/`
- `POST fork/<run_id>/`

!!! warning "Run-level resume, not stream resumability"
    These seed a **new run** from a saved snapshot. They do **not** reattach to
    an interrupted SSE stream — AG-UI has no such primitive, and neither does
    this package. If a client's connection drops mid-run, the events emitted
    while it was disconnected are gone; there is no `Last-Event-ID` replay and
    no way to rejoin the run that was in flight.

    What you get instead is a new run seeded from the last **provider-valid
    boundary**, with a fresh `run_id`. Anything the interrupted run did after
    that boundary is not replayed — which is why the tool-effect ledger exists:
    `list_unresolved_tool_effects(run_id=…)` is how you find out whether a side
    effect landed before deciding to continue.

    The practical consequence for a client: treat a dropped stream as a **lost
    run**, then offer resume as a deliberate action, rather than reconnecting
    and expecting the stream to carry on.

Both **seed a new run from a prior run's last continuable snapshot**. The server
loads that run's snapshot — owner-scoped, so a `run_id` belonging to another user
is a clean `404`, never a leak — injects it as the new run's message history, and
streams the continuation. The client posts a normal `RunAgentInput` carrying
**only the new turn** and a **fresh `run_id`**; the prior turns come from the
snapshot. A resume which answers the calls a run ended on
[continues from those calls](concepts.md#conversation-persistence):

```js
// Continue run "abc" with a new message, as a new run "def".
await fetch("/agent/resume/abc/", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    threadId: "t1", runId: "def", state: {},
    messages: [{ id: "u9", role: "user", content: "and now sort them" }],
    tools: [], context: [], forwardedProps: {},
  }),
});
```

The new run records its own events and snapshots under its `run_id`, with
`parent_run_id` set to the source — so the parent's ledger is **never mutated**.
`resume` and `fork` seed the run in the same way; they differ in the thread they may
write to:

- **A resume continues.** It may be posted with the `threadId` of the run's own thread,
  which afterwards holds what that run left plus the new exchange. Turns after that run
  are no longer in the thread.
- **A fork branches.** It has to be posted with a `threadId` the server holds nothing
  for. The run and its thread stay as they were.

The new run's `RUN_STARTED` names the source as `parentRunId`, the protocol's lineage
field, so a client sees the branch on the stream itself without reading `runs/`.
pydantic-ai's adapter never sets it, so the mount stamps it on every run started through
the `resume/` and `fork/` routes, queued or not; a `parentRunId` already on the event is
kept. A headless run resumed with `answers=` and a child session's first run carry none.

!!! warning "A branch may not land on top of an existing conversation"
    A saved conversation is stored as a whole row, so seeding a thread from
    another thread's run **replaces** what that thread held. `runs/` indexes
    every run the owner has across all their threads, while a client resumes the
    one it picked into whatever thread is open — which is how a user reading
    thread B could pick a run from thread A and lose B's turns entirely.

    So with a `conversation_store` configured, a post that would lose turns
    answers **`409`** and streams nothing:

    ```json
    {"error": "resuming that run would overwrite this thread",
     "run_id": "abc", "thread_id": "t2"}
    ```

    | Route | Refused when the posted `threadId` |
    | --- | --- |
    | `resume/<run_id>/` | is a stored thread the run does not belong to |
    | `fork/<run_id>/` | is any stored thread, the run's own included |

    `run_id` is the run you asked to resume or fork, and "stored" means stored for
    the person asking. A client that offers cross-thread checkpoints should switch
    to the row's own `thread_id` (`runs/` reports it) before resuming, and generate
    a new `threadId` before forking. Endpoints with no conversation store have
    nothing to overwrite and are never refused.

**The server holds a resumed run's history.** The run continues from the
snapshot plus only the client's **new turn**: the messages it posts after its
last assistant (or reasoning) message. A client that replays its whole
transcript is therefore not sent to the model twice, and its thread is not
stored twice. A new turn whose message carries the id of a stored user message
is that message **resubmitted** -- an edit, a regenerate, a retry -- and the
history is cut just before it, so the run replaces that turn (keeping any tool
results the stored turn carried) rather than adding a copy; give a genuinely new
message a new id. The stored thread reads the way the run did: the kept history,
then the new turn as the client posted it. One thing is left out: a tool result
the kept history already answers, whether the cut turn carried it or an earlier
turn did. The run drops the client's copy, and the row would otherwise hold one
call answered twice. Tool results that answer no
pending call, and a client's compaction parts, never reach the run but are
stored as posted. The earlier messages keep the ids the source thread's stored
conversation holds for them, a fork included; see
[Conversation persistence](concepts.md#conversation-persistence). The snapshot is the
model's view and the row is the user's: when a compaction has shortened the snapshot,
the row still keeps every turn stored up to the resumed run (see [Compaction](compaction.md)). A
resume of a run that was never saved replaces the turns stored since, except after a compaction on a
mount [that has no log of the run to read](concepts.md#which-run-a-resume-continues).

The snapshot also keeps the files the model made, and gives them to the new run. A file
cleaned from the source thread is the exception: neither a resume nor a fork gives it to
the model (see [`STORE_FILE_DATA`](configuration.md#store_file_data)).

!!! warning
    Send a **fresh `run_id`** in the resumed request. Send only the new turn, or
    the whole transcript -- either reaches the run as the new turn alone, but a
    transcript costs the bytes for nothing. Reusing the source run's id does
    **not** corrupt its ledger, because
    the harness refuses it by name — *"run_id … is already in the store. Explicit
    `run_id` is single-shot"* — and the source's records are untouched. So there
    is nothing to defend against client-side beyond passing a new id.

    **That refusal arrives as a `RUN_ERROR` event, not an HTTP status**, and could
    not be otherwise: `RUN_STARTED` has already gone out, so the response is
    committed at `200` before the id is ever validated. This is true of *every*
    error a streaming endpoint raises after its first byte, which makes it a
    client-side rule rather than a detail of this endpoint: **read the event
    stream, not `response.ok`.** A client that checks only the status scores these
    runs as successes.

### Two forks into one new thread

With a [`run_store`](detached-runs.md) and a signed-in caller, a run claims its thread
before it starts, and a fork looks for a stored conversation again once it holds the
claim. So of two forks posted at once with the same new `threadId`, one runs:

- While the first is running, the second answers the `409` every busy thread answers,
  `{"error": "the thread has a run in progress", "thread_id": "t2", "run_id": "def"}`.
  Here `run_id` is the run that holds the thread, not the one you forked.
- Once the first has ended and its thread is stored, the second answers the `409` above.

A [queued](queued-runs.md) fork is checked at the same two moments, before anything is
enqueued. The second look uses the request a worker would get, the mount's
`headless_request`.

Without a run store, or for an anonymous caller, nothing claims the thread. A fork into a
thread already stored is still refused, but two forks posted at once into one new thread
both run, and the one saved last is what the thread holds. The same is true of a
conversation store that answers from a copy the request read earlier, as
`DjangoSessionConversationStore` does from the session: its second look cannot see what
the first fork saved. Generate a fresh `threadId` for each fork and neither case arises.

## Discovering what can be resumed

!!! info "The contract"
    The wire shape is the web component's [runs contract](https://artui.github.io/agents-web-components/contract/runs/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

`resume` and `fork` address a run **by id**, so on their own a client can only
continue a run whose id it still holds — which rules out resuming after a page
reload or from another device, most of what durable persistence buys you.
`GET runs/` is the index:

```json
{
  "runs": [
    {
      "run_id": "abc",
      "thread_id": "t1",
      "parent_run_id": null,
      "started_at": "2026-07-27T12:00:00+00:00",
      "continuable": true,
      "preview": "Move standup to Friday at 11:00"
    }
  ]
}
```

**`continuable` is the field that matters.** It reports whether the run has a
saved snapshot to seed from, answered by making the same `latest_snapshot` call
`resume` itself makes — not inferred from event counts. A run that never reached
a provider-valid boundary has no snapshot, so resuming it would start from
nothing: offer the action only where this is `true`, and treat the other rows as
informational (a crashed run worth showing, not worth resuming). Apart from
[a few cases](concepts.md#which-run-a-resume-continues), a run saves one as it
sends its first request, so while it waits for its first reply, or after it
failed before one, it reads `true` and has its prompt as `preview`.

**`preview` is the field a person reads.** It is the run's own prompt, the
newest user message in its snapshot, collapsed to one line and truncated. It
comes out of the snapshot the view already loaded to answer `continuable`, so it
costs no extra query, and it is `null` wherever that snapshot is missing, as
well as where the run's prompt has no words in it. Without it a picker can only
offer a time and an opaque id, which is not a choice: two runs a minute apart
both read "just now", and the id is not something a person recognises.

It is the *newest* prompt because a snapshot holds the whole thread: an AG-UI
client posts every earlier turn with each run, and `resume` and `fork` seed the
source run's history ahead of the new turn. So two runs in one conversation are
named by the turns they answered rather than both by its opening line, and a
resumed or forked run is named by its own turn, with `parent_run_id` showing
where it came from. A run that continues past a tool approval posts no new user
message, so it keeps the question it is still answering. A newest prompt with no
words in it, such as an image with no caption, gives `null` rather than an
earlier run's prompt.

A file a tool opens for the model is not the person's prompt either, though it
reaches the snapshot as a user message: `read_attachment` hands an image or a
PDF over that way, beside the tool's return. A wordless user message in the
same request as a tool's return is passed over, so a run that read an
attachment is named by the question that asked for it. A tool that hands the
model text this way, rather than a file, names the run by that text; no tool in
this package or django-spec-agents does.

The preview is computed when `runs/` is read, not stored with the run, so runs
recorded before an upgrade are named by the current rule with no migration.

Rows arrive **newest first**, which is the view's doing rather than the
store's — a `StepStore` answers oldest-first because the harness protocol says
so.

`parent_run_id` exposes fork lineage, so a UI can show that a run branched from
another rather than listing near-identical transcripts side by side.

Rows are owner-scoped by the store, and nothing on the wire names an owner —
another user's runs are simply absent rather than a `403` that would confirm the
id exists.

**The response is capped at `RUN_LIST_LIMIT`** (default `50`, newest first),
because a row is not cheap: each one loads that run's snapshot and holds its
whole message list resident while the response is built. The cap is applied
before those loads, and a store with `list_newest_runs`, such as `DefaultStepStore`,
does not read the runs it drops at all. There is no `?limit=` on
this route — the step-store protocol offers no offset, so a smaller page would
only be a client asking for less of a list it cannot page through. Raise or
disable it per endpoint with `build_ag_ui_config(run_list_limit=…)`.

## Scoping two endpoints

The ledger keys by `(owner_id, run_id)` and nothing else, so **two mounts handed
the same `step_store` share one user's runs**. A run recorded at
`/internal/agent` is listed by `/public/agent/runs/`, and since
`resume/<run_id>/` addresses a run by id, the same user can continue that
transcript under the public agent's model, tools and guard policy. Owner scoping
cannot catch it: it is the same user on both mounts.

[`ScopedStepStore`][django_ag_ui.ScopedStepStore] partitions the ledger by a
scope name, the way `ScopedConversationStore` partitions thread history:

```python
internal = AGUIServer(
    internal_registry,
    namespace="internal-agent",
    step_store=ScopedStepStore(DefaultStepStore, scope="internal"),
)
public = AGUIServer(
    public_registry,
    namespace="public-agent",
    step_store=ScopedStepStore(DefaultStepStore, scope="public"),
)
```

It wraps the **factory**, not a store, because that is what `step_store=` takes.
The partition is a run-id prefix, so it composes with any implementation and
needs no migration; a run belonging to another scope is simply not found, so a
probe cannot confirm the id exists either. Run ids on the wire are unchanged —
only the storage key carries the prefix.

**Opt in explicitly.** Adding a scope to a mount that has been running hides
that mount's earlier runs from `runs/` rather than migrating them, which is
exactly why wrapping does not happen by itself.
