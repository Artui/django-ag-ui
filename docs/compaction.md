# Compaction and agent skills

A long, tool-heavy run grows its message history until it crowds the model's
context window. [`pydantic-ai-harness`](https://github.com/pydantic/pydantic-ai-harness)'s
**`compaction`** capabilities trim it; its **`Skills`** capability loads folders of
`SKILL.md` instructions on demand.

Both are pure composition over the [`capabilities=`](configuration.md#capabilities)
seam plus the optional `[harness]` extra — **no django-ag-ui code involved**. The
capabilities themselves, and which compaction strategy to pick, are documented
where the seam lives: see
[django-spec-agents' integrations guide](https://artui.github.io/django-spec-agents/integrations/#harness-upstream-capabilities).

```bash
pip install "django-ag-ui[harness]"
```

Compaction takes two capabilities: pydantic-ai's `CompactionThreshold` decides **when** to
compact, and a strategy decides **what to keep**.

```python
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_harness.compaction import SlidingWindowCompaction

server = AGUIServer(
    registry,
    capabilities=[CompactionThreshold(tokens=100_000), SlidingWindowCompaction(keep_messages=40)],
)
```

`CompactionThreshold` takes `tokens`, or a `fraction` of the model's context window. A
fraction needs a known window: where pydantic-ai does not know the model's, set the
threshold's `context_window` too, or it warns once and never asks.

!!! note "Upgrading from harness 0.80 or earlier"

    The `[harness]` extra needs `pydantic-ai-harness>=0.81`, which needs
    `pydantic-ai-slim` 2.81. The package without the extra still runs on
    `pydantic-ai-slim` 2.69.

    From 0.81 a strategy no longer decides when to compact. `max_messages`, `max_tokens`
    and `max_fraction` on a strategy raise a `TypeError` when the server is built: remove
    them, and add a `CompactionThreshold` to the same list. There is no threshold in
    messages, so a `max_messages` becomes a number of `tokens` or a `fraction`.
    `CompactOnRequest` no longer takes a strategy: list the strategy next to it.

    A `CompactionObserver` stays around the strategy. Do not wrap `CompactionThreshold`
    or `CompactOnRequest` in one: they ask for a compaction and never do it, so there is
    nothing to observe.

## Choosing a strategy

Every strategy is a capability, so each goes in the same `capabilities=` list. Two cover
most mounts:

| Strategy | What it keeps | What it writes |
| --- | --- | --- |
| `SlidingWindowCompaction` | the newest messages and the first user message | a note that says how many messages it left out |
| `RelevanceCompaction` | the steps a judge model scores as needed, verbatim | a summary of the rest, or shortened results without a `summarizer` |

And two capabilities ask for a compaction. Use either, or both:

| Trigger | When it asks |
| --- | --- |
| `CompactionThreshold` | the history passes a token count or a share of the context window |
| `CompactOnRequest` | the model calls its `compact_context` tool at a break in its task |

`RelevanceCompaction` calls its judge model once per step, so give it a small, fast
model:

```python
from django_ag_ui import CompactionObserver
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_harness.compaction import RelevanceCompaction, SummarizingCompaction

server = AGUIServer(
    registry,
    capabilities=[
        CompactionThreshold(fraction=0.8),
        CompactionObserver(
            RelevanceCompaction(
                "anthropic:claude-haiku-5-5",
                summarizer=SummarizingCompaction(model="anthropic:claude-haiku-5-5"),
            )
        ),
    ],
)
```

`CompactOnRequest` puts the timing in the model's hands. It only asks: the strategy beside
it compacts, before the next model request. `min_tokens` refuses a request that would save
little, and `max_per_run` caps the requests in one run. Without a `CompactionThreshold` in
the list, the history is compacted only when the model asks, or when the model's provider
refuses a request as too long:

```python
from django_ag_ui import CompactionObserver
from pydantic_ai_harness.compaction import CompactOnRequest, SummarizingCompaction

server = AGUIServer(
    registry,
    capabilities=[
        CompactionObserver(
            SummarizingCompaction(model="anthropic:claude-haiku-5-5", keep_messages=6)
        ),
        CompactOnRequest(min_tokens=30_000, max_per_run=2),
    ],
)
```

Compaction changes what the **model** sees; the stored conversation keeps every turn and
step the run streamed. With step persistence, the two live in two stores:

- The step store's snapshot holds the compacted history. A resumed or forked run seeds
  the model from it, so the model's next request carries only what the strategy kept.
- The stored conversation row holds the full transcript. A resume keeps every turn stored
  up to the run it resumes, under the id it was first stored under, then adds the new turn,
  so a reloaded thread shows the whole conversation. Turns stored after that run are
  dropped. A run that compacted and ended before it was saved, as when its worker was
  killed, has no place in the row: resuming it keeps every stored turn, whenever it was
  stored. Where the compaction left out the run's own prompt, the resume takes it from the
  run's log if the mount has a `run_store=` and the user is signed in; otherwise it is
  missing from the thread. See [Conversation persistence](concepts.md#conversation-persistence) for the threads this
  cannot be told apart from. A run that compacts its own earlier steps still
  stores every answer, reasoning, tool call and result it streamed, and every
  [message a tool enqueued](concepts.md#conversation-persistence), app and file it showed, in the
  order it streamed them, under the ids it streamed them with. An answer the compaction removed is
  stored as it streamed, without its citations or the model that gave it.

`SummarizingCompaction(keep_user_messages=True)` also keeps the newest user messages it
summarized, as copies after the summary. The copies are for the model: the thread still
stores each prompt once, under its own id, however often the run compacts. Resuming a run
that ended before it was saved takes that run's prompt from the copy, cut to
`keep_user_messages_max_chars` where it was longer.

Resuming a run that compacted its own prompt away keeps every stored turn up to the end of that run,
also where two turns were answered with the same words. A run left with no prompt, no public tool call
and no result can be told only by its answers. Where several stored turns gave the same ones, nothing
says which is its own, and every stored turn stays, those after the run too. See
[which run a resume continues](concepts.md#which-run-a-resume-continues).

Every strategy writes a `CompactionPart` into the history where the messages were. Its
`kind` is `"summary"` from a strategy that summarizes (`SummarizingCompaction`, or
`RelevanceCompaction` with a `summarizer`), and `"truncation"` from one that does not,
such as `SlidingWindowCompaction`, whose part is a note such as "8 earlier messages
(~900 tokens) were left out." The part lives only in the step store. It is never
streamed and never stored in the row: the row is the transcript, and the part is the
model's view of it.

A [guide](guides.md) the model loaded stays loaded when a compaction drops the messages
that loaded it. pydantic-ai records the load again after the part, and a resumed run reads
that record, so the guide is still offered there.

An edit or regenerate of a turn the compaction dropped is refused. When the new turn
resubmits a prompt that the row stores before the end of the resumed run and the snapshot
no longer holds, the run ends in `RUN_ERROR` before the model is called. So does one
[where the thread cannot tell](concepts.md#which-run-a-resume-continues). The refused turn claims no run and is never
queued, so the stored conversation and the thread's run status are left as they were.
A queued fork the worker refuses, because its source thread moved on after it was
queued, gives its claim back the same way: where the store can release a claim (a
django-spec-agents `ResumableRunStore`), the thread keeps the status it had before.
Edit a turn the snapshot still holds, or resume from an earlier run.

That is the whole adoption. The rest of this page is about the one thing that
composition alone cannot give you: **telling the user it happened.**

## Why an indicator needs code at all

Compaction is deliberately invisible. It runs inside pydantic-ai's `compact_history`
hook, between two model requests, and nothing about it reaches the AG-UI stream. For the
model that is exactly right. For a person
watching a long conversation it is not: earlier turns quietly stop informing the
answers, with no explanation for the change in behaviour.

So `django-ag-ui` observes it and puts it on the wire.

## Turning it on

Wrap the strategy in `CompactionObserver`, and leave the threshold bare:

```python
from django_ag_ui import CompactionObserver
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_harness.compaction import SlidingWindowCompaction

server = AGUIServer(
    registry,
    capabilities=[
        CompactionThreshold(tokens=100_000),
        CompactionObserver(SlidingWindowCompaction(keep_messages=40)),
    ],
)
```

Opt-in by construction: pass the strategy unwrapped and you get today's behaviour
with nothing emitted. Wrapping changes **only** what the client is told — the
compaction itself is untouched, because `CompactionObserver` subclasses
pydantic-ai's `WrapperCapability`, measures around two hooks, and delegates the rest of
the protocol (ordering, deferral, hook introspection) to the wrapped capability. The two
hooks are `compact_history`, where every harness strategy compacts, and
`before_model_request`, where a capability of your own may trim the history.

## What reaches the client

Each firing produces one standard AG-UI `ACTIVITY_SNAPSHOT` event:

```json
{
  "type": "ACTIVITY_SNAPSHOT",
  "messageId": "compaction-3f1c…",
  "activityType": "compaction",
  "content": { "removed": 8, "before": 10, "after": 2 }
}
```

An activity event rather than a `CUSTOM` one, so the wire stays vanilla AG-UI —
any AG-UI client can render it as an activity message, and ours is not
privileged. The event is interleaved **immediately before** the events of the
turn that ran with the shortened history, which is where a reader wants it.

Each firing gets a fresh `messageId`: a compaction is a distinct occurrence in
the transcript, not a mutation of a previous one.

Handle it with `@ag-ui/client`'s `onActivitySnapshotEvent`, matching on
`activityType === "compaction"` (exported as `COMPACTION_ACTIVITY_TYPE`).

### What the numbers count

`before` and `after` count the messages of the conversation, and `removed` is the
difference: how many messages the model no longer sees. The note or summary a compaction
writes is not one of them, nor is an earlier one, a message that holds only the system
prompt, or a record pydantic-ai keeps of a loaded capability. So `removed` is the number a
sliding window's first note gives, and a compaction that replaces one message with a note
still reports `1`.

One model request reports one compaction. When the provider refuses a compacted request as
too long, pydantic-ai discards that compaction and compacts again, and the event carries
the second.

## What it does not detect

Detection is a message-count comparison across the wrapped hook.

So a strategy that **rewrites** history without dropping a message does not register.
`SummarizingCompaction` replacing twenty messages with one summary does; `ClearToolResults`,
which empties old tool results in place, does not. That matches what the indicator claims
(turns were dropped) rather than over-promising a general "history was modified" signal.

## Concurrency

The observer records into a per-run [`ContextVar`](https://docs.python.org/3/library/contextvars.html),
not into itself. A consumer builds the capability once at configuration time and
the same instance serves every request, so instance state would interleave
concurrent runs into each other's transcripts. Context variables are per-task, so
each run reads and writes its own.

A capability used outside this transport — a management command, a test — simply
has no sink bound and records nothing.
