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

To hear how each run ended, [extend the store's `finish`](recipes.md#hear-that-a-run-ended).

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
or its last one once it has ended. Any process can answer, since everything it needs is in
the run store. How it follows a live run is in [How a reader follows a run](#how-a-reader-follows-a-run).

With `Accept: text/event-stream` the answer is an AG-UI stream that replays the whole run and
then follows it to its end:

1. The run's `RUN_STARTED`, without its `input`. A client adds the messages of an `input`
   before it reads the snapshot, so one that held nothing would show the new prompt above
   the earlier history. The JSON answer below keeps the `input`.
2. One `MESSAGES_SNAPSHOT`: the thread the run began on, its new turn included. The run logs
   that thread as it starts, so the question shows before the conversation row is saved. The
   charts and surfaces that [`thread_activity_source=`](charts.md#putting-a-pushed-chart-back-on-reload)
   returns are in it, as on `threads/<id>/`, except what the run draws itself.
3. Every later event of the run, each with an SSE `id:` holding its sequence number, until
   `RUN_FINISHED` or `RUN_ERROR`. A tool call that names a parent which is not an assistant
   message is sent without that parent, since the client would refuse it. An event that names a
   message, tool call or activity which the snapshot holds for another agent is sent without its
   `subagentRunId`, for the same reason. The client then changes the one it holds, as a client
   that watched the run did.

**A stream starts over whatever `after` says.** A client that reconnects may send the last
`id:` it received, and still gets the snapshot and every event: the snapshot takes it back to
where the run began, and the events bring it forward again. Only the JSON page starts after
`after`. AG-UI 1.0 has no resumption, so this route is an extension of the protocol.

`after=0` is also the first view of a run queued for a worker. The stream waits for the
run's first event. If a run ends with no `RUN_FINISHED` or `RUN_ERROR` in its log, the
stream closes on a `RUN_ERROR` with the message `the run ended without finishing` and a
`code` that is the thread's end reason, or its status. A lapsed lease, for example,
gives `interrupted`.

#### Once the run has ended

While a run is live, its replay opens with the thread as the run logged it, and an edit or a
deletion of the stored thread does not show. Once the run has ended, the opening follows the
stored thread:

- **A deleted thread's earlier turns do not come back.** `DefaultConversationStore` deletes the
  log too, so nothing is replayed: the stream is one `RUN_ERROR` with the message `the run ended
  without finishing`, and the JSON page has no events. With a store that leaves it, the replay shows the run's own new
  turn (the messages after the last answer the client posted) and what the run did. A run whose
  save failed, on a thread with no row, reads the same. `thread_activity_source=` is not asked
  for either.
- **Messages a host removed, edited or added show as the row has them**, with these exceptions:
    - What the run streamed is replayed as it was streamed, and an earlier message the run wrote
      to, called a tool from or drew over opens as it was before the run. Neither an edit to such
      a message nor its removal shows.
    - The run's own new turn stays if it is removed. An edit to it shows.
    - A thought, an activity (such as a chart) or a subagent's message removed on its own stays,
      since a row may lack one that nobody removed. It goes when the message it belongs to is
      removed, or when the whole thread is emptied.
    - An activity a host adds to the stored thread on its own, with no message, does not show.
    - A message added after the run's answer comes before that answer.
- **Results [a page stored as it stopped at its limit](concepts.md#a-run-that-met-the-pages-limit) end the replay**, after what
  the run did.

A mount with no conversation store has no row to follow, so its replays always open with the
logged thread.

#### A client that already holds the run

`@ag-ui/client` drops the messages it holds that a snapshot leaves out, so the run's events
write them again from the start. It makes an exception for `reasoning` and `activity` messages
when the snapshot has none, which would write a held thought twice. So:

- **The snapshot can hold blank messages**, up to and including the run's first thought, when
  the thread itself holds no thought. The run's events fill them. A client that held nothing
  gets them too.
- **The snapshot's `metadata` is `{"@ag-ui/client": {"authoritativeActivityTypes": null}}`**, which
  tells the client to drop every activity the snapshot leaves out. The run's events draw the
  run's own again.

#### Where the messages can differ

Unless the stored thread changed after the run, a client that starts with nothing ends with the
messages that a client which watched the run holds. These cases are left:

- **An earlier turn's pushed chart, with no source to return it.** A client that rejoins a later
  turn loses a chart an earlier turn pushed, even one it has on screen, during the run and after
  it. The stored thread [does not keep it](charts.md#a-pushed-chart-is-not-in-the-stored-thread),
  and the client drops what the snapshot lacks. It stays if the chart was in the messages posted to
  the run, or if [`thread_activity_source=`](charts.md#putting-a-pushed-chart-back-on-reload)
  returns it.
- **A chart the source returns without a place.** One with no `after_message_id` comes after the
  run's new prompt. While the run is live, one the run has stored but not yet sent can show there
  too, before the run draws it. One placed after a message the thread does not have is left out
  until the run has ended. A client that rejoined while the run was live does not get it when the
  run ends, only from another read of the thread. On a rejoin after the end, a chart the run's log
  does not draw, placed after the run's own answer, comes before that answer, where `threads/<id>/`
  puts it after.
- **A patch other than a `replace` to a chart an earlier turn drew.** The source returns the chart
  with the patch already in it, and the replay sends the patch again, so
  `{"op": "add", "path": "/points/-", "value": 2}` leaves `[1, 2, 2]` where a client that watched
  has `[1, 2]`. Patch by replacing values, as
  [`chart_points_delta`](charts.md#updating-a-chart-in-place) does, or send a new snapshot.
- **A client that loaded a stored thread without one of its thoughts or charts.** If it keeps its
  own messages, what it lacked, or an activity the run drew over it, comes after them instead of
  in its place.
- **A tool call whose id another agent used earlier in the thread**, as when the subagents of two
  delegations both number their calls from one. A client that watched the run shows one call for
  both, in the earlier place. A replay leaves the earlier call and its answer out, and shows the
  run's own call where the run made it. It keeps the earlier call, and shows what the watching
  client does, if it opened before the run started its own, or if the run first answered the
  earlier one.
- **A tool call id the run starts twice, with activities drawn over two messages**, for a client
  that already holds messages of the run. A thought can come out of its place. A host that
  rewrites the event stream can cause this.
- **A file posted inline.** Its bytes show only where the stored thread still holds the message
  unchanged.
- **A log an older release wrote.** It does not hold the thread, so the replay works it out from
  the stored one, and can get messages out of order, twice or without the text they had before the
  run. This ends when the log is pruned. The same can happen where the store refused the log's copy
  of the thread.
- **A turn from a mount with no `run_store=`**, where two mounts share a conversation store. The
  replay is of the last run that has a log. The later turn can show before what that run did, and
  a call that run made can be missing.

### What a run's log keeps

**Each run's log holds a copy of the thread it began on**, without inline file bytes, beside the
run's own events, so a long thread is copied once per run. Code of yours that reads the log
through the run store finds it after `RUN_STARTED`, as a `CUSTOM` entry named
`ag_ui.thread_before_run`. The events can hold file bytes, and so can the input a
[queued run](queued-runs.md#a-detached-browser-start) keeps as its first entry.

All of it stays until the log is pruned, and **nothing prunes a log unless you schedule it**:

```bash
python manage.py agent_store_prune_run_logs --older-than 24h
```

It deletes the logs of `DefaultRunStore` whose run ended longer ago than that, and never a live
run's. A run store of your own needs its own pruning.

Removing or editing one message does not change the logs of runs that began while it was there.

A copy the store refuses is left out with an error in the log. The run goes on, and its replay
opens from the stored thread. If the run is killed, a resume of it can lose
[parts of earlier turns](stored-threads.md#what-is-still-lost).

During a rolling deploy, or after a rollback, a server still on 0.130.0 sends the new entry to
the thread's owner with the run's other events, on the JSON page too.

**Deleting a thread in `DefaultConversationStore` also deletes its runs' logs and step snapshots**, once the owner has
no other conversation with that id in any scope. A live run keeps its own. See [What deleting a conversation
removes](https://artui.github.io/django-spec-agents/storage/#what-deleting-a-conversation-removes).

**A conversation store of your own deletes neither.** After a deletion there, and for a run that was live when its
thread was deleted, this package still serves the thread's owner the last run, until its log is pruned:

- The stream sends that run's new turn and its events.
- The JSON page sends the same, with the new turn in the `input` of `RUN_STARTED`.

Neither sends the logged copy of the thread, and the logs of earlier runs are not served. They are
all still in your database. With no conversation store there is nothing to tell a deletion by, and
the stream sends the logged thread too.

If you must erase what a person deletes:

- Schedule the command, with an `--older-than` within the time you have to erase it. To erase at
  once, with a conversation store of your own, call django-spec-agents' `delete_thread_records` after the deletion. It
  covers `DefaultRunStore` and `DefaultStepStore`.
- Threads deleted before django-spec-agents 0.77.0 left their logs and snapshots. The page above has a loop that
  removes them.
- Cancel a live run and let it end before you delete its thread. With a conversation store that has `save_existing`, such as
  `DefaultConversationStore`, a run that ends after the deletion does not save the thread again, but its log and snapshots
  stay, and a run that is still queued ends as `cancelled` when a worker takes it up. With any other store both save the thread
  too, so cancel a queued run as well.
- Remember the other copies. A step store's snapshots hold the run's history too, and the command
  does not touch them. For `DefaultStepStore`, schedule [`agent_store_prune_runs`](https://artui.github.io/django-spec-agents/storage/#pruning-the-runs-of-old-threads)
  too. A step store of your own needs its own deletion.

### Upgrading to 0.144.0

Since 0.131.0 each run's log holds a copy of the thread the run began on. For an older log, a resume used to work the
thread out from the logs of the runs before it. 0.144.0 no longer does, so **delete the old logs when you
upgrade, and keep the command on a schedule**. This is for every project with a `run_store=`:

```bash
python manage.py agent_store_prune_run_logs --older-than 24h
```

- `--dry-run` reports how many logs would go, and deletes nothing.
- The command keeps the logs of a thread that waits on an answer, however old. Such a thread was saved when it began to wait,
  so it is whole once it is answered. The logs go with a later run of the command, which is why it needs the schedule.
- If you upgrade from before 0.131.0 directly, the logs of the last day are old ones too, and `24h` leaves them. A later run
  of the command deletes them.
- The command deletes from `DefaultRunStore` only. For a run store of your own, delete the logs written before you
  installed 0.131.0 yourself.
- A pruned run can still be resumed from its steps, and its stream can no longer be replayed. If it was killed, an answer
  that broke off is gone. If the history was compacted too, the run's own prompt and the turn before it can go.

Where the old logs stay, a resume can lose parts of earlier turns or bring back parts that were replaced, mostly where runs
of the thread were killed or failed. An edit of a prompt from such a run can be refused once the history was compacted.
That is
normally permanent for that message: logs deleted before the killed run is resumed often avoid it, and deleted later they
seldom do. Deleting the logs does not bring a lost turn back. [What is still
lost](stored-threads.md#what-is-still-lost) lists the cases.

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
and at 500 at most. `done` is `true` on the last page of a run that has ended. Entries that no
client is sent, such as the thread the run began on, are left out, so `seq` has gaps and a page
can hold fewer events than `limit`, or none, before the last. Each page
carries an `ETag`, and a request that sends it back in `If-None-Match` gets a `304` while
nothing has changed. An `after` or `limit` that is not a whole number in range gets a `400`.

### Cancel a run

`POST <mount>threads/<id>/cancel/` records a cancel for the thread's live run and answers
`202` with `{"thread_id": ..., "cancel_requested": true}`. The run's owner acts on it the
next time it renews its lease, about every ten seconds. A thread
with no run in progress gets a `404`. The route is checked by CSRF unless the mount
says otherwise.

The cancelled run's stream, and each replay of it, ends with `RUN_FINISHED`. Its `outcome` is
`{"type": "cancelled"}` when the run's client declared AG-UI 1.0 on
`RunAgentInput.protocolVersion`, and absent when it did not, since an older client refuses the
outcome. What counts is the client that started the run, not the one that follows it. A
[headless run](#start-a-headless-run) has no such client and always carries the outcome, so
follow one with `@ag-ui/client` 1.0 or later. A queued run cancelled before a worker takes it
up has no events, and its stream closes on a `RUN_ERROR`.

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
  authorizes the run: the mount's `get_user`, `authorize`, `throttle` and `before_run` are not
  consulted. Its [`headless_throttle`](configuration.md#headless_throttle) is, when it has one.
- **History comes from the thread.** The prompt is the run's only new message. The
  thread's stored conversation is its history. It carries no client tools.
- **Capabilities are added.** `capabilities=` are composed into the run beside the
  mount's own.
- **Starting.** `start` returns as soon as the run has claimed its thread. A thread that
  another run holds raises
  [`ThreadBusyError`][django_ag_ui.agent.thread_busy_error.ThreadBusyError].
- **Cancelling.** `cancel(thread_id, principal)` records a cancel. The run acts on it
  the next time it renews its lease.

### When the limit is spent

A mount's [`headless_throttle=`](configuration.md#headless_throttle) refuses a run before it claims its
thread, with [`HeadlessThrottledError`][django_ag_ui.agent.headless_throttled_error.HeadlessThrottledError]
and its `retry_after` in seconds. Nothing starts it later by itself. What is left depends on who asked:

| Who asked | What happens |
| --- | --- |
| Your code, through `start`, `run_to_first_stop` or `start_from_sync` | The error is raised to it. With a `queue=`, `start` raises at the call and enqueues nothing. |
| `start_session`, the child-session tool | The model is told that the run was not started and in how many seconds to try again. Its own run goes on, and no child is listed. |
| A wake: a message, a child's report or an answer for an idle or parked thread | It is logged with the error. The message stays queued and unread, and a thread that waits on a question keeps waiting. |
| A routine's firing, "run now" included | The firing fails on its worker with the error. The routine stays on, and its next firing is tried as usual. |
| Work a named agent does | The item ends `failed`, with the error's name in its `reason`. Its parent thread is sent one report, that it failed and that none of it was done. |

The message of a refused wake is read by the thread's next run, whoever starts it, or by the next wake:
another message, or `await waking_queue.wake(thread, request=request)` on your `WakingInboundQueue`. **A
thread that waits on a question starts no other run meanwhile**, so call that once the limit allows it, or
a child may wait until its parent writes again.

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
route loads them only while the run store shows that run as its thread's `waiting` run,
or as its last run with no end recorded: a server that is killed just after a run asked
leaves the thread `failed` with the reason `interrupted`, and
[the answer is still taken](tool-approval.md#a-question-whose-run-was-killed).
Any other run id is resumed from its last settled step or, where the post answers the
browser calls a connected client's run ended on, [from those
calls](concepts.md#conversation-persistence). One with neither answers `404`, and an
approval of a call that is no longer parked runs nothing, unless a run that was stopped or failed before the call
started [gave it back](tool-approval.md#one-approval-runs-a-call-once). On a django-spec-agents
`ResumableRunStore` (`DefaultRunStore` is one) the resume claims the thread only while
it is still parked on that run, in the claim's one conditional update, so of two resumes
of one park the approved call runs once: the other answers `409` naming the run that
holds the thread, or `404` once it has ended. A thread that is `idle` because [the page stored the results of its
calls](concepts.md#a-run-that-met-the-pages-limit) is resumed the same way, once.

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

A parked call of a [connector](connectors.md)'s tool also lists `metadata.connector`, under the
keys the live stream's interrupt has, so a card drawn after a reload, or on a routine's thread,
names the server and can offer "Always allow":

```json
{"destructive": false, "kind": "approval",
 "connector": {"id": "7", "name": "Linear", "host": "mcp.linear.app", "editable": true,
               "sharedCredential": false, "canAlwaysAllow": true}}
```

It is recorded when the run parks, so a connector renamed or re-shared since is listed as it was
then, and the save of an "Always allow" still decides. `canAlwaysAllow` is left out where the
policy could not say. No other call has the key, nor does a thread an earlier version parked.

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
A child's start carries its limits too, and its budget only if it has one. Turn on
`enforce_budget` once every process, web processes included, runs django-spec-agents 0.78 or later.
An older worker refuses a start with a budget, and an older process does not count its runs and can
save the thread without its budget.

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
has: neither the sweep nor a second delivery fails an item whose run has stopped. The same goes for
a run refused before its first step because a link of its chain lost access after the worker checked
it: the item is recorded as failed first, so its parent is told of that once. A run that fails
before its first step for any other reason has its end recorded only when the job returns.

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
plain text). `agentName` is the id of the mount that ran the child. A child that acts as a
[named agent](mentions.md#agents-under), or that one started, also has `agentHandle` and `shownName` where the agent
has a name of its own. The entry's `content` stays in the framed form the model saw:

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

Deleting a thread with `DefaultConversationStore` ends its wait in a `DefaultRunStore`, so an answer
to a call it parked is a `404` and runs nothing. A queued answer whose thread is deleted before a
worker takes it runs nothing either: the run ends as `cancelled`.

A thread can also go without ending its wait: your own code deletes the rows, or a store of yours
does not end it. A child's limits were kept on its thread and are gone with it, so on a mount with
`inbound_queue=` an answer to such a call is a `409`, for a person's own conversation too, since the
two can no longer be told apart. A mount without `inbound_queue=` has no child sessions, and still
runs such an answer.

Every seam a run reaches takes a request: the stores, `deps_factory`, the MCP bridge and
`step_store`. A headless run gets the mount's `headless_request(principal)`, an
`HttpRequest` whose `user` is the principal, with no session. Override it in a subclass
when one of your hooks reads state that your middleware sets, or
[to tell runs apart](recipes.md#tell-runs-apart).
The request has no posted input: `body` and `read()` give `b""`, and `POST` and `FILES` are
empty. An empty body still fails `json.loads`, so a hook that parses it checks first.

`AGUIHeadlessRunner`, and a mount with `firing_queue=`, refuse at startup a mount whose headless runs cannot
work. Without a session there is nowhere for a `DjangoSessionConversationStore` to keep a thread, so that
store is refused, also inside a `ScopedConversationStore`. Inside one it is accepted if your
`headless_request` override gives the request a session, and a subclass of it is always accepted there. A
subclass of `ScopedConversationStore` over the session store is accepted too, since it may keep such a thread elsewhere. A
`ScopedConversationStore` over a `NullConversationStore` is accepted too: its headless runs complete and keep
no history, so each run sees its own prompt alone.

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
