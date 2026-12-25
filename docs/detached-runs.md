# Detached and headless runs

A run normally lives inside its response. If the browser goes away, the run is cancelled
and the partial exchange is stored. A **run store** lets a run outlive its response, so
two more things become possible:

- **A detached run.** The browser asks for its run to carry on after the browser
  disconnects. The run finishes and is stored as if the browser had stayed.
- **A headless run.** The server starts a run itself, with no browser at all. A
  routine's firing or a parent run's child does this.

With no run store, a mount works exactly as before: no claim, no 409 and no detach.

## Configure a run store

`run_store=` takes a django-spec-agents
[`RunStore`][django_spec_agents.RunStore]. The reference
`DefaultRunStore` lives in the same app as the reference conversation store:

```python
from django_ag_ui import AGUIServer
from django_spec_agents.contrib.store.default_conversation_store import (
    DefaultConversationStore,
)
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore

agent = AGUIServer(
    registry,
    id="assistant",
    conversation_store=DefaultConversationStore(),
    step_store=DefaultStepStore,
    run_store=DefaultRunStore(),
)
```

When an authenticated user starts a run, three things happen:

- **The run claims its thread.** If another run still holds the thread, the start gets
  a `409` that names the holder:
  `{"error": "the thread has a run in progress", "thread_id": ..., "run_id": ...}`.
  A run id that was used before gets a `409` of its own.
- **The run is logged.** An owner task, separate from the response, writes each AG-UI
  event to the run's log as it happens. Consecutive deltas are merged into one entry
  when they belong to the same text message, the same reasoning message, or the same
  tool call's arguments. While deltas keep arriving the merged entry is cut about every
  half second, and the last one is written with the next event, so a long tool call
  writes a few entries rather than one per token. The
  transcript, partial output included, stays in the conversation store.
- **The run keeps a lease.** It renews the lease while it runs. If a cancel has been
  recorded for the thread, the run ends as a cancel.

An anonymous run is never claimed, logged or detached. Its owner scope needs a browser
session.

### Why the log write is awaited

The owner waits for each log write before it takes the next event, so a slow database
slows the run's live stream. Handing the writes to a background writer would take that
cost off the stream, and was considered and rejected for two reasons:

- **A crash loses the unwritten tail.** The run reads as interrupted either way, but a
  reattach would show less of it than the client saw live.
- **A lost claim is seen late.** The store answers a write for a run that no longer holds
  its thread by refusing it, and that refusal is what cancels the run. With writes in the
  background, a run that lost its thread would keep streaming until the next flush.

Merging deltas is what keeps the number of writes down instead.

## Detach a run

The client opts in for each run, through `RunAgentInput.forwardedProps`:

```json
{"forwardedProps": {"detach": true}}
```

The response carries the same events as before. If the client disconnects, only its
subscription closes: the run finishes, its transcript is stored, and no cancel is
audited. A run that did not ask to detach is still cancelled when its client
disconnects.

A browser run detaches only on a mount with `RUN_TIMEOUT_SECONDS` set, because a run
that nobody returns to needs an end of its own: the
[cancel route](#reattach-and-cancel) stops a run only when a client asks. On a mount without it, a
run that asks to detach is cancelled on disconnect as before. The headless runner
requires `timeout=` for the same reason.

On a mount with a `firing_queue=`, a detached browser run is enqueued for a worker
instead and its POST answers `200 {"thread_id", "run_id"}`; see
[Queued runs](queued-runs.md#a-detached-browser-start).

The owner task runs on the event loop that served the request. To outlive the request
it needs a loop that outlives it, which means ASGI. Under WSGI the run starts on the
loop that drains the buffered response and finishes there, so the response carries the
whole run and `detach` has nothing to outlive. A restart loses any run in flight:
its lease lapses, and the store then reports the thread as `failed` with the reason
`interrupted`.

A run store that fails while a run is going ends the run: the open stream closes on one
`RUN_ERROR` with the code `error`, its words withheld unless
[`INCLUDE_DETAIL`](configuration.md#tool_failure) is on, and the run is audited as failed.

A client that leaves while a run's end is being recorded does not undo it: the write is
waited for, for at most 30 seconds, and the thread is free once it lands. If the store
has not answered by then, the write is given up and logged, and the lease lapses as above.

## Reattach and cancel

!!! info "The contract"
    The wire shape is the web component's [thread-runs contract](https://artui.github.io/agents-web-components/contract/thread-runs/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

A mount with a run store serves two more routes per thread. Both answer only the
thread's owner, with the same authentication as the endpoint, and a `404` for a thread
that is not theirs.

### Read a run's events

`GET <mount>threads/<id>/events/?after=<seq>` reads the log of the thread's current run,
or its last one once it has ended. `after` is a sequence number within that run, `0` to
read from the start. Any process can answer, since everything it needs is in the run
store. How it follows a live run is in [How a reader follows a run](#how-a-reader-follows-a-run).

With `Accept: text/event-stream` the answer is an AG-UI stream that replays the run and
then follows it to its end:

1. The run's `RUN_STARTED`, without its `input`. A client adds the messages of an `input`
   before it reads the snapshot, so one that held nothing would show the new prompt above
   the earlier history. The JSON answer below keeps the `input`.
2. A `MESSAGES_SNAPSHOT`: the stored conversation, then the run's new turn (the messages
   after the last answer the client posted, without inline file bytes) where the row does
   not hold it yet, without the messages this run streams, followed by the run's messages
   as they stood at `after`. A run still in flight shows the question it is answering this
   way, before the conversation row is saved. When the run reasons after `after`, the
   snapshot can also hold [blank messages](#a-client-that-already-holds-the-run) for the
   events to fill.
3. Any tool call the client would move an answer to if the snapshot held it: its
   `TOOL_CALL_START`, its arguments in one `TOOL_CALL_ARGS`, and its `TOOL_CALL_END`. Most
   replays have none.
4. Any answer to a call of an earlier turn that the thread holds a later message after: its
   `TOOL_CALL_RESULT`, and its opaque value if it has one. A client that holds the thread
   would put it below that message if the snapshot held it. Most replays have none.
5. The start event of each item still open at `after`: a text message, a tool call with
   its arguments so far in one `TOOL_CALL_ARGS`, a reasoning span or message, a step, or
   a subagent.
6. Every logged event after `after`, each with an SSE `id:` holding its sequence number,
   until `RUN_FINISHED` or `RUN_ERROR`.

The replay passes `@ag-ui/client`'s `verifyEvents` from any `after`, and leaves a fresh
client with the messages a client that watched the whole run holds. The same is true of a
client that loaded the stored conversation first, except for the place of an activity that
conversation does not hold and of some late answers: see
[A client that already holds the run](#a-client-that-already-holds-the-run). A client
that reconnects can send the last `id:` it received. The items are re-opened after the
snapshot, not before, because the client's reducer would otherwise mark a tool call
it already holds for argument replacement. AG-UI 1.0 has no resumption, so this route is
an extension of the protocol.

`after=0` is also the first view of a run queued for a worker. The stream waits for the
run's first event. If a run ends with no `RUN_FINISHED` or `RUN_ERROR` in its log, the
stream closes on a `RUN_ERROR` with the message `the run ended without finishing` and a
`code` that is the thread's end reason, or its status. A lapsed lease, for example,
gives `interrupted`.

#### A client that already holds the run

`@ag-ui/client` drops the messages it holds that a snapshot leaves out, except those of a
role the snapshot has none of: it keeps its own `reasoning` and `activity` messages then. A
client that loaded the finished run's row, or that saw the reasoning live and replays from
before it, would keep the run's reasoning, and the replayed events would write the same text
into it again. Two additions to the snapshot prevent that:

- **The snapshot also holds the run's messages after `after` as blanks, up to and including its
  next reasoning message, or its last activity if that comes later.** It does so for reasoning
  when the snapshot as described above has none and the log holds some after `after`, and for
  activities on the same terms, whether or not the conversation row is saved. So a replay from
  `after=0` of a first turn that reasons or draws opens with blank messages, for a client that
  held nothing too. A text or reasoning message has an empty `content`, an assistant message has
  no tool calls yet, and a blank keeps the `subagentRunId` of its message. An activity is an
  empty assistant message under its id when the blanks end at the reasoning message, and is
  there with the content it was first drawn with when they run on to the last activity, or when
  the run first names its id with a `replace: false` drawing. A call that shares its message's
  id is there with empty arguments. A message the run later draws over stands in as it first
  was, or as an empty activity where the client would otherwise refuse a later call or move an
  answer. A tool result is there only where its own event would put it elsewhere. Each blank
  sits where a client that stayed connected has that message. The blanks stop early at a message
  that would make the client refuse a later call, or whose id the run ends with twice.
  A message drawn over while a call in it is still open is a blank too, and the replay reopens
  the call in it and then draws the activity again, as a client that stayed connected saw it.
  No event is skipped: each blank is filled by the run's own events, which
  follow, and a client holding the run keeps its copies where they are.
- **For activities, when the stored conversation holds some and the snapshot as described above
  has none, the snapshot's `metadata` is
  `{"@ag-ui/client": {"authoritativeActivityTypes": [...]}}`**, naming the types of the stored
  activities. It tells the client that an activity of these types which the snapshot leaves out
  is gone, and the run's events draw it again in its place. When only the blanks hold an
  activity, the list is empty, so the client keeps the activities of earlier turns it holds.

A replayed client holds the run's messages in the order a client that stayed connected holds
them: text, reasoning, tool calls, activities patched once, and each tool result after the call
it answers. Three cases are not covered:

- **An activity the stored conversation leaves out, for a client that loaded the thread.** A
  chart a tool pushed, for example, is
  [not in it](charts.md#a-pushed-chart-is-not-in-the-stored-thread). Such a client gets the
  activity once, but not always in the order the run drew it.
- **An activity of an earlier turn that the stored conversation leaves out**, for a client that
  holds it, when the replay opens after the run drew an activity of its own, or the stored
  conversation holds one of the same type. The client drops it.
- **A late answer to a call of an earlier turn, where the stored conversation does not show where
  it belongs**, for a client that holds a message after that call. This happens when the run is
  saved and did nothing but answer, when the stored conversation lacks the thought or prompt after
  the call, or when the run answers again under a result id the thread already holds. The answer
  can then come after that message. In the last case, when the stored conversation also lacks an
  activity that came after the first result, such as a pushed chart, the chart and the tool result
  can swap places. Pydantic-AI gives each result an id of its own.

#### Where the messages can differ

The messages can also differ when a run draws an activity under an id that something else in
the thread uses:

- **A tool call whose own id is also the activity's id.** A host tool can stream such an activity
  through `ToolReturn.metadata`. A client that watched the run holds both under that id. A
  replay can drop the call, show the activity twice, or put messages in a different order.
- **A tool call id the run starts twice, with an activity drawn under the id of the message that
  holds the call.** A replay can show an answer out of place, the call twice, or the arguments of
  the first start. At some points in such a run 0.112.0 replayed the messages correctly and later
  versions do not. Pydantic-AI gives each response a message id of its own, so its runs do not
  do this; a host that rewrites the event stream can.
- **An activity drawn over a message of an earlier turn.** Once the run is saved, the stored
  conversation holds the activity and not the message it replaced, so the replay works out what
  was there from the run's events, and cannot always tell. Before that too, a tool's answer can
  come after the messages that followed its call, instead of right after the call.
- **An activity drawn twice over a message of the main agent, with a subagent's tool call naming
  that message afterwards.** The client can refuse the whole replay, with an error that the
  call's `subagentRunId` does not match its parent message, and show none of it.

Give each activity an id that nothing else in the thread uses, and have a subagent's tool calls
name only the subagent's own messages. Then none of these can happen.

Four more cases need no activity, only a message id used twice:

- **A tool result under the id of the message that holds an open call.** A replay can put the
  messages in a different order, leave out the open call, or show the call or the result twice.
- **A subagent's text under the id of a message that another agent's tool call opened.** A client
  that watched the run accepts it. A client that replays it can refuse the whole replay, with an
  error that the text's `subagentRunId` does not match the message's opener.
- **A tool call that names the thread's last message as its parent, when that message has no text and
  holds a call with no answer yet.** If the same run also answers a call from before that message, then
  once the run is saved a replay shows the message with the new call and without the one it held.
- **Text a run adds to a message of an earlier turn.** A client that watched the run adds the new text
  to the message. A replay shows only the new text, without what the message held before, whether or
  not the run is saved.

Give each tool result and each agent's message an id of its own, and have a run write text and start
calls only in its own messages. Then none of these can happen.

### How a reader follows a run

The stream follows a run that is still going in one of two ways:

- **From memory, in the process that owns the run.** Each server keeps the runs it owns,
  keyed by owner, thread and run id. A reattach that this process owns subscribes to the
  run's feed first, then reads the log once for the replay. After that it takes each new
  entry from the feed as the owner writes it, and skips any it already replayed. It reads
  the log no further. The feed carries the logged entries, merged deltas included, so
  they have the same sequence numbers as the log. Each event arrives once, across the
  seam from replay to live.
- **From the store, anywhere else.** A reattach served by another worker or process reads
  the log after its cursor. When nothing is new and the run is still live, it waits on the
  run store's `wait`, if the store is a
  [`WatchableRunStore`](https://artui.github.io/django-spec-agents/storage/) such as
  `DefaultRunStore`, for up to ten seconds, and reads again. A store without `wait` is
  read again every half second, as before. A run whose owner died without finishing
  shows as failed once its lease lapses. The reader sees that when its wait times out.

An anonymous request has no owner to key on, so it always reads the store. Turn the
in-memory path off with [`LIVE_REATTACH`](configuration.md#live_reattach), for a
deployment where a reattach never lands in the process that owns the run. A miss reads
the store in either case.

Without that `Accept` header the answer is one JSON page of raw entries:

```json
{
  "thread_id": "t1",
  "run_id": "r1",
  "status": "running",
  "events": [{"seq": 1, "event": {"type": "RUN_STARTED", "...": "..."}}],
  "after": 1,
  "done": false
}
```

Pass `after` back to read the next page. `limit` caps a page at 100 entries by default,
and at 500 at most. `done` is `true` on the last page of a run that has ended. Each page
carries an `ETag`, and a request that sends it back in `If-None-Match` gets a `304` while
nothing has changed. An `after` or `limit` that is not a whole number in range gets a `400`.

### Cancel a run

`POST <mount>threads/<id>/cancel/` records a cancel for the thread's live run and answers
`202` with `{"thread_id": ..., "cancel_requested": true}`. The run's owner acts on it the
next time it renews its lease, about every ten seconds. A thread
with no run in progress gets a `404`. The route is checked by CSRF unless the mount
says otherwise.

A single sub-agent task of the run, rather than the whole run, is steered, answered or
cancelled through `threads/<id>/tasks/`: see [Task controls](subagents.md#task-controls).

## Start a headless run

[`AGUIHeadlessRunner`][django_ag_ui.agent.headless_runner.AGUIHeadlessRunner]
implements django-spec-agents'
[`HeadlessRunner`][django_spec_agents.HeadlessRunner] over one or more mounts. Each
mount is keyed by its `id`:

```python
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner

runner = AGUIHeadlessRunner(agent)

stop = await runner.run_to_first_stop("assistant", "Summarise today's tickets", user, timeout=300)
```

- **Startup checks.** The runner refuses a mount, when it is built, that has no `id`, no
  `run_store`, or no `step_store`. It also refuses a mount whose conversation store is
  `NullConversationStore` or `DjangoSessionConversationStore`.
- **`timeout=` is required.** It is passed to the run as pydantic-ai's `timeout=`. A run
  that passes it ends `timed_out`, with the partial kept.
- **The principal must be a user.** An anonymous principal is refused. The caller
  authorizes the run: the mount's `get_user`, `authorize` and `throttle` are not
  consulted.
- **History comes from the thread.** The prompt is the run's only new message. The
  thread's stored conversation is its history. It carries no client tools.
- **Capabilities are added.** `capabilities=` are composed into the run beside the
  mount's own.
- **Starting.** `start` returns as soon as the run has claimed its thread. A thread that
  another run holds raises
  [`ThreadBusyError`][django_ag_ui.agent.thread_busy_error.ThreadBusyError].
- **Cancelling.** `cancel(thread_id, principal)` records a cancel. The run acts on it
  the next time it renews its lease.

## A run that parks

A run on a mount with a run store that ends on deferred calls finishes `waiting`, not
`completed`, and its thread reads `waiting` until a run takes it up. The thread's
`waiting` holds a `RunWaiting` for every such call, approvals first, each with:

| Field | Value |
| --- | --- |
| `kind` | `approval` for a gated call, `question` for a tool that raised `CallDeferred(kind="question")`, `external` for any other deferred call |
| `summary` | the call's `APPROVAL_PROMPTS` entry, or its tool's name |
| `tool_call_id` | the call's id; the run's `RUN_FINISHED` interrupt for it is `int-<tool_call_id>` |
| `destructive` | `ToolGuard.requires_approval` for the call's tool, whether the guard is on or not |

A browser run's own client tools count only when the run is detached: a connected client
answers their calls itself, so a run that ends on them alone finishes `completed`, as
before. A headless run's `RunStop` carries the same `waiting` tuple.

An answer to a parked run resumes it through `resume/<run_id>/`, with `resume` naming
every interrupt the thread lists (a client tool's call is answered by its tool message).
A resume that leaves a call unanswered is a `400` naming those calls in `unanswered`,
before the thread is claimed, so the park stands and a full answer can follow; so is an
answer to some of a parked thread's calls on the plain route.
The mount saves the messages of a run that ends on open calls. For a parked run the
route loads them only while the run store shows that run as its thread's `waiting` run.
Any other run id is resumed from its last settled step or, where the post answers the
browser calls a connected client's run ended on, [from those
calls](concepts.md#conversation-persistence). One with neither answers `404`, and an
approval of a call that is no longer parked runs nothing. On a django-spec-agents
`ResumableRunStore` (`DefaultRunStore` is one) the resume claims the thread only while
it is still parked on that run, in the claim's one conditional update, so of two resumes
of one park the approved call runs once: the other answers `409` naming the run that
holds the thread, or `404` once it has ended.

## Thread status

!!! info "The contract"
    The wire shape is the web component's [threads contract](https://artui.github.io/agents-web-components/contract/threads/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

With a run store, each row of `GET <mount>threads/` also carries its thread's run status,
read from the run store and never written by the list. Every key is additive, so an older
client ignores them; without a run store the rows carry none of them.

| Key | Value |
| --- | --- |
| `status` | `idle`, `running`, `waiting` or `failed`; a thread no run claimed reads `idle`, and a run whose lease lapsed reads `failed` |
| `last_read_at` | when the caller last marked the thread read (ISO 8601), or `null` |
| `reason` | with `failed` only: `error` (the run raised) or `interrupted` (its lease lapsed); a timeout reads `idle` and keeps its reason server-side |
| `interrupts` | with `waiting` only: the protocol's interrupt list, one per call the run parked on |
| `run_id` | with `waiting` only, on a mount that serves `resume/<run_id>/` (one with a `step_store=`): the parked run's id, the one that route accepts; absent otherwise, so its presence means the row is answerable in place |
| `agent_id` | the mount's `id=`, when it has one |

The `run_id` assumes the mount's conversation, run and step stores are scoped alike
([Multiple endpoints](configuration.md#multiple-endpoints)): two mounts sharing an unscoped
conversation and run store, and only one a step store, list each thread on both: the mount
with the step store names a `run_id` for the other mount's parked runs too, and answers
their `resume/<run_id>/` with a `404`, having no snapshot of them. A `step_store=`
added to a mount with threads already waiting likewise advertises run ids it has no
snapshot for: the client's resume gets a `404` and the thread is answered in its
conversation.

A client answers a waiting row from the row alone: it POSTs the answer to `resume/<run_id>/`
with the row's `run_id`. The `run_id` changes when the thread parks again on a new run, so
it also changes the list's ETag.

An interrupt is an AG-UI `Interrupt` sharing its `id` and `toolCallId` with the one the
protocol uses for the call, so a client answers a parked approval with `@ag-ui/client`'s
`buildResumeArray` and the `resume/<run_id>/` route above:

```json
{
  "id": "int-call-9",
  "reason": "tool_call",
  "message": "Delete the invoice?",
  "toolCallId": "call-9",
  "metadata": {"destructive": true, "kind": "approval"}
}
```

`message` is the `RunWaiting` summary, `reason` is `tool_call` for every kind (each is a
deferred tool call) and `metadata.kind` keeps `approval`, `question` or `external`, which is
how a client tells them apart: a resume entry answers an approval only. No
deadline is stored, so there is no `expiresAt`. A run parked on several calls lists one
interrupt for each, approvals first.

`AGUIServer(name=, description=)` says who the mount is: when it or `id=` is set, the
list body carries `"agent": {"id", "name", "description"}` beside `threads`.

### Poll or stream the list

Both transports carry the same body, so a client keeps one parser:

- **Poll.** The list answers with an `ETag` over its body and `Cache-Control: private,
  no-cache`; send it back as `If-None-Match` and an unchanged list answers `304`.
- **Stream.** `Accept: text/event-stream` on the same URL streams a frame each time the
  body changes, polling the stores every two seconds, with `id:` the body's ETag and
  `data:` the body itself. A reconnect sending `Last-Event-ID` skips the first frame while
  the list is unchanged. The stream lives five minutes, then ends; `EventSource` reconnects
  on its own with `Last-Event-ID`, and the reconnect checks the caller's authentication
  again, so a signed-out session is refused at most five minutes late. The stream needs
  ASGI: under WSGI the same request is answered as a poll, with the JSON body and the
  `ETag`. The list does not wait on the run store's `wait`, which watches one run's log.
  The list changes on events a run log does not record, such as a new thread or a
  rename, and every streamed token would wake it. A browser `EventSource` treats that JSON answer as a fatal error and does not
  reconnect, so a client that may meet a WSGI deployment falls back to polling on the
  stream's `error`. Both answers carry `Vary: Accept`, since one URL serves either by that
  header.

An `If-None-Match` naming the list's current `ETag` answers `304` whether it is the exact
tag, a weak `W/"..."` copy (what `GZipMiddleware` turns it into), one of a list, or `*`.

### Mark a thread read

`POST <mount>threads/<id>/read/` sets the thread's `last_read_at` to now and answers `204`.
A thread the caller does not own answers `404`. A thread no run ever claimed has no run
state to mark, so it stays `null`. The route is mounted with a run store and a
conversation store, and it follows the mount's `csrf_exempt=`, as `cancel/` does.

## Child sessions

A child session is a thread with a parent: django-spec-agents' child-session tools start
one through `start(..., parent=, lineage=)`, which saves both on the child's conversation
before it returns, so `DefaultChildSessionIndex` lists the child under its parent at once.
`parent` is a `ThreadRef` in any scope, so the child may run on another agent.

The start also names the parent run as `parent_run_id`, and the child's first
`RUN_STARTED` carries it as `parentRunId`, so a client can tell which run of the parent
thread started the child. It is the parent's AG-UI run id: the mount hands that id to
pydantic-ai as the agent run's own, so `RunContext.run_id` is the id the client saw. A
wake that resumes a child parked on a question names the parked run the same way. A
queued start carries `parent_run_id`, and a routine firing's `routine_id`, to the worker.

Each row of `GET <mount>threads/` carries that link as `parent`, with or without a run
store: `{"thread_id": "...", "scope": "..."}` for a child, where `scope` is the parent's
agent id or `ScopedConversationStore` scope (`null` in an unscoped store), and `null` for
a thread of its own. A child listed by another mount names its parent in the parent's
scope, so a client opens the parent from the mount whose `agent_id` matches `scope`.

Every run of that thread keeps its parent's bounds, the first included, whether a headless
start, a browser turn into the child, a resume after an approval, or a headless wake: the
mount rebuilds the stored lineage with `child_lineage_for` and composes it into the run.
A browser turn into a child marks its report as one the user joined, so the parent knows
the result may reflect the user's direction. The child sees only the
tools its parent had, a tool its parent gated still asks for approval, and the run's
settle enqueues a report on the parent's inbound queue. A run that parks reports nothing.
A mount that serves child sessions names its queue, and `id=` names the agent each report
comes from:

```python
agent = AGUIServer(
    registry,
    id="helper",
    run_store=DefaultRunStore(),
    step_store=DefaultStepStore,
    conversation_store=DefaultConversationStore(),
    inbound_queue=DefaultInboundQueue(),
    child_spend=spend,
)
```

A thread parked on a question is resumed with `start(..., answers={tool_call_id: text})`:
the run continues the stored history with those answers and sends no new prompt. The
start claims the thread only while it is still parked on the run it read, so of two
answers to one park the model runs once: the other raises `ThreadBusyError` naming the run
that holds the thread, or django-spec-agents' `RunNotParkedError` once that run has ended.
`answers` must cover every call the thread is parked on: one that leaves a call open
raises [`PartialAnswerError`][django_ag_ui.agent.partial_answer_error.PartialAnswerError]
naming those calls before the claim, queued or not, and the park stands.
A start that fails after its claim, or a queued one whose enqueue is refused, gives the
claim back where the store can, so the thread stays parked and the answer can be sent again.
`wake_thread` resumes a parked thread this way when every call the park waits on is a
question ([a run that parks](#a-run-that-parks)) and an `ANSWER` is pending on the
child's inbound queue for each: each answer resumes its call with its text.

After a headless run's end is recorded, the runner calls django-spec-agents'
`wake_thread` for its thread when mail arrived during the run, so a message that landed
after the run's last read starts the thread again; a queued run counts mail from when it
was enqueued, not from when a worker took it up. On a worker the woken run is finished
[before the job returns](#what-a-worker-finishes-before-its-job-returns). Mail that was already
pending when the run started does not wake it again, since a mount that does not read
its queue would otherwise wake forever, and a run that failed does not wake. Nor does a
child session's thread that was deleted, or unlinked from its deleted parent, while its run
was going, since the limits its parent set went with it: its mail waits for the thread's
next run.

A wake starts nothing for a thread the mount's conversation store does not hold: one that was
deleted, that never ran, or whose first run failed before it was saved. Its mail stays queued.
A mount with no conversation store has nothing to check, so there every thread is woken.

A run a page started wakes its thread the same way when the mount's `inbound_queue=` is
django-spec-agents' `WakingInboundQueue`, through that queue's `runner` and `timeout`:
detached or not, a resume, or one cut short by its client leaving or a person's stop. So
a child's report that lands after the page's run last read its inbox is answered without another message
from the user. The wake follows the end of the page's stream, so it never delays it, and a
wake that fails is logged and leaves the mail for the thread's next run. A page's run wakes
nothing on a mount whose queue is any other, for an anonymous user, or under WSGI, where
the event loop ends with the response.

### What a worker finishes before its job returns

The event loop a queued worker or `start_from_sync` runs on may close once its call returns,
and a run still going there would be cancelled. So `run_to_first_stop` returns only once every
run started inside it has ended or parked too:

- a wake of its own thread;
- a wake of another thread, such as the asking thread's reply to a child's report, whichever
  `AGUIHeadlessRunner` the host's `WakingInboundQueue` starts it on;
- a child session it started, as from a routine firing on a worker, and the reply to that
  child's report;
- whatever those runs wake or start in turn.

A runner with a `queue=` still enqueues the run, and the job does not wait for that one.

When an answer is already waiting as a run parks on its question, the wake at that run's end
resumes the thread, and the resumed run gets the answer but not the rest of the thread's mail,
such as a child's report. The runner therefore wakes the thread again once the resumed run has
stopped, unless it failed, and one further run reads everything that is left. If the worker is
killed during the resumed run, that mail stays held for that run's `timeout` and 30 seconds, and
then waits for the thread's next run.

Each of these runs has its own `timeout`, and one that is going when the job's `timeout` passes is
finished. After that moment, though, only the job's own run may still start one, and one more for
the rest of the mail when the first resumed its thread with an answer. A `start` from any other
raises `RuntimeError`, which ends two threads that keep waking each other. A refused wake is
logged, and its message stays queued for the thread's next run.

So a job may last its own `timeout` and then as long as the longest run it started, or two of them
in a row when the first was such a resume. Give the
worker's own time limit room for both: a job killed there cuts its runs off, as any killed worker
does. The outcome is still the first run's, but whoever waits for it hears it only when the job
returns.

A work item does not wait for that. Its end is recorded
[when its own run stops](https://artui.github.io/django-spec-agents/work-items/#when-an-items-end-is-recorded),
before its parent thread is told, so give `settle_stranded_work` the `timeout` that `run_work_item`
has: neither the sweep nor a second delivery fails an item whose run has stopped. One end is still
recorded only when the job returns: that of a run that failed before its first step, as when a link
of its chain lost access after the worker checked it. A minute past that `timeout`, a sweep or a
second delivery settles such an item while its job waits for the reply, and its parent is told of
the failure twice.

A wake counts only when it is made inside `run_to_first_stop`, on its event loop. One made
before or after that call, as when a task of yours sends a thread a message with
`async_to_sync(queue.enqueue)(...)`, or by a tool that opens an event loop of its own, is not
waited for, and its run is cut off if that loop closes.

django-spec-agents itself finishes two replies made outside that call: to a work item its worker
refused, or could not check, and to one that `settle_stranded_work` settled. So a sweep can last as
long as the replies it causes.

### A message no user wrote says where it came from

The wake's own line is no user's words, so `wake_thread` passes
`prompt_metadata={"origin": "wake"}` to a runner that declares
`accepts_prompt_metadata = True`, as this package's does, and the runner stores it as the `metadata` of that
user message, queued or not; the model sees only the text. The reports and questions the
wake then hands the model ride the run's enqueued-messages activity, and each of its user
entries carries the `metadata` its part was built with: `origin` is `"task_output"` for a
child's report or `"task_question"` for its question, and `task` names it (`taskId`,
`threadId`, `agentName`, `outcome` on a report, `questionId` on a question, and `body`, the
plain text). The entry's `content` stays in the framed form the model saw:

```json
{"role": "user", "content": "<task_output …>all done</task_output>",
 "metadata": {"origin": "task_output",
              "task": {"taskId": "c1", "threadId": "c1", "agentName": "helper",
                       "outcome": "ok", "body": "all done"}}}
```

The stored activity carries the same, and so does a replay of server-held history. A
part with no metadata, such as a line the tool enqueued itself, carries none.

`inbound_queue=` without `id=` is refused at startup, and a run of a child thread on a
mount with no queue raises `ImproperlyConfigured` rather than run unbounded. `child_spend=`
is optional; given, the run counts against the child-session budgets as well.

A child's limits are kept on its thread, so they go when the thread is deleted. An answer to a call
a deleted thread parked is therefore a `409` on a mount with `inbound_queue=`, for a person's own
conversation too, since the two can no longer be told apart. A queued answer whose thread is
deleted before a worker takes it runs nothing. A mount without `inbound_queue=` has no child
sessions, and still runs such an answer.

Every seam a run reaches takes a request: the stores, `deps_factory`, the MCP bridge and
`step_store`. A headless run gets the mount's `headless_request(principal)`, an
`HttpRequest` whose `user` is the principal, with no session. Override it in a subclass
when one of your hooks reads state that your middleware sets.
The request has no posted input: `body` and `read()` give `b""`, and `POST` and `FILES` are
empty. An empty body still fails `json.loads`, so a hook that parses it checks first.

### Work a named agent does

django-spec-agents runs a work item, a task for a [named agent](mentions.md#agents-under), in a
thread of its own. The thread's stored lineage has a **chain**: the agent first, and the person it
works for last. A mount that serves such threads takes your `AbstractWorkItem` model:

```python
agent = AGUIServer(
    registry,
    id="helper",
    run_store=DefaultRunStore(),
    step_store=DefaultStepStore,
    conversation_store=DefaultConversationStore(),
    inbound_queue=DefaultInboundQueue(),
    work_items=TeamWork,
)
```

- **Every run of the thread acts as the chain**, the first included: a worker's, a browser turn
  into it, a resume, a wake. It does so with a parent thread or without one. Once a run holds the
  thread, and before the agent starts, the mount looks every link up again with
  `act_as_stored_chain` and `work_items.principal_resolvers()`.
- **A link that may no longer act ends the run with `RUN_ERROR`** before any model request, and the
  parent thread, when there is one, is told.
- **`ctx.deps.user` may be `None`.** That is a standing duty, work no person asked for:
  `ctx.deps.principal` is then the agent, within `ctx.deps.charter`. A tool that reads
  `ctx.deps.user` has to allow for it.
- **A work item's thread with no stored lineage is refused**, since it would run as the person
  alone: a browser gets a `409`, and a headless or queued start raises
  [`WorkItemThreadError`][django_ag_ui.WorkItemThreadError]. Nothing is claimed. The `409` is the
  same for any signed-in caller, so it tells someone who already has the thread id that the id is a
  work item's, and nothing about the owner or the agent. The thread of the last firing of a
  [routine with an `actor`](routines.md#a-routine-that-runs-as-a-named-agent) is refused the same
  way once it is deleted. A thread deleted in the instant its run begins ends that run with
  `RUN_ERROR`, and nothing of the turn is saved.
- **A fork of such a thread is a thread of the person's own.** It runs as the person, without the
  chain or its limits.
- Without `work_items=`, or a `routine_model=` whose
  [routines run as named agents](routines.md#a-routine-that-runs-as-a-named-agent), a run of a
  thread with a chain raises `ImproperlyConfigured`. With either, the
  mount needs `id=` and `inbound_queue=`.
- [Routine tools](routines.md) are not offered there: they would write the person's routines.

What is built from the request still acts as the person the request is for: the caller's
[connectors](connectors.md), stored [skills](user-skills.md) and attachments, and any hook of
yours that reads `request.user`. For [memory](memory.md#the-wiring), take the namespace from
`memory_namespace_for_run(ctx.deps)`, which is the agent's own in such a run.

### Delete a parent

A mount deletes a thread through its own conversation store, which knows nothing of the
thread's children in other mounts. Give it `child_threads=`, a callable returning the
`AGUIHeadlessRunner` that holds every mount, and give the runner the `index=` it walks:

```python
store, run_store = DefaultConversationStore(), DefaultRunStore()
runner: AGUIHeadlessRunner | None = None
planner = AGUIServer(
    registry,
    id="planner",
    run_store=run_store,
    step_store=DefaultStepStore,
    conversation_store=ScopedConversationStore(store, scope="planner"),
    child_threads=lambda: runner,
)
helper = AGUIServer(
    registry,
    id="helper",
    run_store=run_store,
    step_store=DefaultStepStore,
    conversation_store=ScopedConversationStore(store, scope="helper"),
)
runner = AGUIHeadlessRunner(planner, helper, index=DefaultChildSessionIndex(run_store))
```

It is a callable because the runner is built from the mounts. `DELETE <mount>threads/<id>/`
then keeps the thread's children: it records a cancel on every descendant whose run holds
its thread, in that descendant's own mount, so a running grandchild stops too. An idle
descendant is left alone, and one parked on a question keeps its park, since a cancel
reaches only a run that holds the thread. It clears each direct child's `parent` and
`lineage` in the child's own mount, so the child lists as a thread of its own there, and
it deletes the thread last. A
child is found in the mount whose `id` is its scope, so give each mount's
`ScopedConversationStore` the mount's id as its scope; in an unscoped store it is found in
its parent's mount. The whole tree is resolved first: a child in a scope no mount of the
runner serves raises `LookupError`, and nothing has changed; through the route, that
`DELETE` answers `409` with the error rather than `204`.

With `index=`, every mount's conversation store must be an `UnlinkableConversationStore`
(`DefaultConversationStore` is one, and so is a `ScopedConversationStore` over one), or
the runner is refused at construction. `child_threads=` without `id=` is refused too.
Without `child_threads=`, `DELETE` deletes the one thread, as before.

`GET <mount>threads/<id>/children/`, mounted with `child_threads=`, lists the thread's
children in every scope, oldest first; the shape is the
[threads contract](https://artui.github.io/agents-web-components/contract/threads/)'s, and this is django-ag-ui's example:

```json
{"children": [
  {"thread_id": "c1", "agent_id": "helper", "status": "running"}
]}
```

`agent_id` is the child's scope (`null` in an unscoped store), and the status keys are a
thread row's, without `last_read_at` and `run_id`: `reason` when failed and `interrupts` when
waiting.
Like every route it is the caller's: another owner's children are absent, and a thread the
caller does not own answers `404`.
