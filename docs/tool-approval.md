# Human-in-the-loop tool approval

A **server-side** tool runs mid-stream: by the time the browser sees the tool
call, the agent has already executed it. So the `destructive` flag on a
[`@tool`][django_ag_ui.tool] (and the `x-confirm` prompt) reaches only the
model as a hint — it is **not** a gate. This page shows how to add a real
server-side gate: a destructive tool **pauses** for the user to approve or deny
before it runs.

The whole flow rides the AG-UI protocol's own **interrupt / resume** mechanism —
the wire stays vanilla AG-UI, no custom events. The two halves live in two
packages:

- **Server (this package):** the `TOOL_GUARD` setting flips destructive tools to
  *require approval*, so instead of executing they **defer** and the run finishes
  on an interrupt.
- **Client (the web component):** it renders an inline approval card and, on the
  user's decision, resumes the run with the answer. Any version of
  `@artooi/agents-web-components` does this — no configuration, the gate is driven
  entirely by the server.

## Turn the gate on

The gate is **off by default** (no surprise gates). Opt in with the
[`TOOL_GUARD`](configuration.md#tool_guard) setting:

```python
DJANGO_AG_UI = {
    "MODEL": "anthropic:claude-sonnet-5-6",
    "TOOL_GUARD": {"ENABLED": True},
}
```

Now any **destructive** tool defers for approval. A tool counts as destructive
when:

- it is a registry tool declared `@tool(destructive=True)`; **or**
- it is an MCP-bridged tool whose MCP `readOnlyHint` annotation is `False`
  (selectors are read-only, services mutate — the bridge maps this automatically,
  and a project can override it per registration); **or**
- it is an **in-process** spec attached through
  [`service_specs=`](configuration.md#service_specs) whose MCP annotations say
  `readOnlyHint` is `False`, which the toolset writes for every `ServiceSpec`
  (a `SelectorSpec` is read-only), as the MCP bridge does without the MCP
  hop; **or**
- its JSON Schema carries the `x-destructive` stamp at the root, which is what
  [`build_input_schema`][django_ag_ui.build_input_schema] writes — so a tool you
  attach through `toolsets=` with a schema derived by that helper is gated
  without being in the registry; **or**
- its name is listed in `TOOL_GUARD["REQUIRE_APPROVAL"]` (force-gate a tool that
  isn't flagged destructive).

A hint has to **say** the tool mutates. An absent `readOnlyHint`, a missing stamp
or metadata of another shape leaves the tool alone — silence is not a claim, and
`REQUIRE_APPROVAL` is the answer for a tool whose source declares nothing.

!!! note "Why all four"

    The guard once read only the MCP bridge's metadata key, so the *same* spec was
    gated over the bridge and ungated in process: a transport swap silently
    removed the gate. Every release of django-spec-agents, this package's
    runtime, reads all four.

`TOOL_GUARD["EXEMPT"]` un-gates a name even if it is destructive (`EXEMPT` wins).

```python
from django_ag_ui import ToolRegistry, tool

registry = ToolRegistry()


@tool(registry, destructive=True, confirm="Delete this project?")
def delete_project(project_id: int) -> dict:
    """Permanently delete a project."""
    ...
    return {"deleted": project_id}


@tool(registry)  # read-only → never gated
def list_projects() -> list[dict]:
    """List the caller's projects."""
    ...
```

## What the user sees

1. The model calls `delete_project`. Because it is gated, the tool **does not
   run** — the run finishes on a `RUN_FINISHED` *interrupt* outcome carrying the
   tool call id and an approve/deny response schema.
2. The web component renders an inline **approval card** next to the tool-call
   card, showing the tool and its arguments.
3. The user decides:
   - **Approve** → the client resumes the run; the server runs the tool and its
     result streams back into the same card, and the model continues.
   - **Deny** → the client resumes with a *cancelled* answer, so the model learns
     the tool was declined and responds accordingly; the card settles as
     declined. Denying is **not** the same as stopping the run — the model still
     gets a turn to react.

A **Stop** while an approval card is open denies every open card and cancels the
run.

Only `function`-kind tools are gated: a client-registered (frontend) tool is
already gated in the browser by the web component's confirmation card, and an
output tool is not executed.

## What the card asks

An interrupt carries the question the client will show, and pydantic-AI generates
it from the call itself:

```
Approve delete_project({"project_id": 7, "cascade": true})?
```

Accurate, and not something to put in front of a person. Two sources replace it,
in this order:

**1. The tool's own `confirm=`.** A destructive registry tool already carries a
human-readable question — the one the web component asks when *it* gates the call
in the browser — and the server-side gate now asks the same thing:

```python
@tool(registry, destructive=True, confirm="Delete this project and everything in it?")
def delete_project(project_id: int) -> None:
    """Delete a project."""
```

**2. `APPROVAL_PROMPTS`, for tools whose schema carries none.** A spec tool
reaching the agent in-process, or a bridged MCP tool, has no `confirm=` to read.
Name them per endpoint, which also overrides a tool's own wording:

```python
AGUIServer(
    registry,
    service_specs=spec_registry,
    config=build_ag_ui_config(
        tool_guard=ToolGuardConfig(enabled=True, require_approval=frozenset({"move_event"})),
        approval_prompts={"move_event": "Move this event, saving straight away?"},
    ),
)
```

or globally in settings:

```python
DJANGO_AG_UI = {"APPROVAL_PROMPTS": {"move_event": "Move this event?"}}
```

The phrase is stamped onto the interrupt's `metadata` as **`x-confirm`** — the
same key the web component already reads off a tool's schema for a browser-side
confirmation, so one concept covers both gates. A tool with neither source keeps
the generated question, and an interrupt whose tool supplied its own `x-confirm`
(by raising `ApprovalRequired(metadata=...)`) is left alone: it has said something
more specific than any static mapping can.

That text is stored with the waiting run, so it is still asked after a reload: the
thread list sends it as the interrupt's `message`, ahead of any prompt configured for
the tool. An `x-confirm` that is blank or not a string is not stored. A run that was
already waiting when you upgraded keeps the text it was stored with, the configured
prompt or else the tool's name.

## Who answered an approval

A call answered by something other than the person (a reviewer model, a routine's
grant) carries the answerer in its tool result's `metadata.answered_by`, for example
`reviewer:<model>` or `routine:<id>`. The run stamps it on `TOOL_CALL_RESULT` and on the
stored `ToolMessage` from the result part's own `metadata["answered_by"]`, in `metadata`
only: there is no top-level `answered_by` key. A person's own answer carries no mark.

The stored message is the record. Each resumed run re-dumps history without the mark, so
it is copied back from the source thread's stored messages; a mark on a `ToolMessage` the
client posts is dropped, never trusted.

## After the approval: telling the page

An approved call runs a **server-side** tool, which means it can change data the
host page is showing without the page hearing about it. Approving a booking writes
the row; a calendar that fetched its events on mount keeps showing the week it
loaded, and nothing has gone wrong from either end's point of view.

Two channels close that gap, and they are not interchangeable:

- **The client's own signal.** The web component fires `ag-ui-run-finished` when an
  interaction ends, listing the tools that ran and which side ran them, so a host
  can refetch when any of them was a server tool. Needs nothing of the agent.
- **[Shared state](shared-state.md).** A tool mutates `ctx.deps.state` and returns
  a `STATE_SNAPSHOT`, which the component applies and reports. Richer — the two
  ends are editing one object — but it needs the *agent* to emit it, which is not
  the host page's decision to make.

### Ordering note

`TOOL_GUARD` composes a `ToolGuard` capability alongside the audit capability.
`build_agent` relies on each capability declaring its own ordering
(`AuditCapability` pins itself innermost, so its record describes the tool's own
execution, and `ToolFailurePolicy` outermost, so it converts a failure last) —
you don't need to order them yourself. A call the guard holds for approval runs
no tool until it is approved, so audit records it only once it is resumed and
runs.

## Custom clients

The gate is pure AG-UI, so any client can drive it — you don't need the web
component. A bespoke client:

1. POSTs a `RunAgentInput` as usual.
2. On a `RUN_FINISHED` whose `outcome.type == "interrupt"`, reads
   `outcome.interrupts[]` (each carries a `toolCallId` and a `message`).
3. Collects the user's decisions and POSTs a follow-up run with
   `RunAgentInput.resume[]` — one entry per interrupt, keyed by interrupt id,
   `status: "resolved"` (with `payload.approved = true`) to run the tool or
   `status: "cancelled"` to deny it. The interrupt id is `int-` and then the call's id: send it back
   as the interrupt's `id` gave it, also where the call's own id starts with `int-`.

**The resumed request carries two things, and the second is easy to miss.** The
`resume[]` array answers the interrupt; it does not describe the call being
resumed. That call has to be in `messages[]` as well — the assistant turn holding
the pending tool call, with **no tool message beside it**, because nothing has run
yet:

```json
{
  "messages": [
    {"id": "u1", "role": "user", "content": "delete project 7"},
    {"id": "a1", "role": "assistant", "content": "",
     "toolCalls": [{"id": "call-1", "type": "function",
                    "function": {"name": "delete_project", "arguments": "{\"project_id\": 7}"}}]}
  ],
  "resume": [{"interruptId": "int-call-1", "status": "resolved", "payload": {"approved": true}}]
}
```

Send the answer without the call and the run has no deferred request to attach it
to: it simply starts the turn over. The web component gets this right because it
keeps the agent's message list; a hand-rolled client has to remember it.

**Send the call as the server streamed it**: the same id, tool name and arguments. Where the
mount keeps a record of what it held ([which mounts do](#which-approvals-are-checked)), an
approval runs a call only if that record holds it for this user and this thread. Send the
arguments string back unchanged: spacing and the order of the keys do not matter, but `1.0`
and `1` count as different values. Expect these answers:

| Answer | When |
| --- | --- |
| `400` with `error`, `interrupt_ids` and `thread_id` | An `interruptId` in `resume[]` does not start with `int-`. `interrupt_ids` lists each one as it was sent. Nothing runs, not even for the correct answers beside it, and a call that is held stays held. A resume and a post of the whole thread both get it, on every mount. |
| `400` with `error`, `interrupt_ids` and `thread_id` | An answer in `resume[]` is not valid, or one `interruptId` has two different answers. A `resolved` answer needs a `payload` whose `approved` is `true` or `false`; `editedArgs`, if sent, is an object, and `reason` is text. `interrupt_ids` lists each such id once, and `error` does not repeat what was sent. Nothing runs, not even for the correct answers beside it, and a call that is held stays held, so the correct answer still works. A resume and a post of the whole thread both get it, on every mount. The same answer sent twice is taken once. |
| `400` with `error`, `calls` and `thread_id` | A resume answers a call and sends the prompt that led to it again, edited or not, without the call. A prompt that is sent again [cuts the thread there](concepts.md#which-run-a-resume-continues), so the call would be gone. `calls` names each such call. Nothing runs, the edit is not stored, and a call that is held stays held. Send the answer alone, or [post the whole thread](#an-edited-prompt-and-an-answer) with both. |
| `404` with `error`, `calls` and `thread_id` | The record holds no call for the answers named in `calls`: the call is another one, has already been answered, is being answered by another request, or the thread has moved on. Nothing runs and the thread stays as it was, not even for the other answers in the request. A call that is held stays held. |
| `409` with `run_id` | The thread has a run in progress, which `run_id` names. Needs a `run_store=`. |
| `409` with `error` "that run id was used before" and `run_id` | The request's own `runId` is one a store already holds. No approval is taken: send the answer again under a new `runId`. With only a `step_store=`, this needs one that [hands an approval to one run](#one-approval-runs-a-call-once), and an answer to a held call. |

To change the arguments, leave the posted call as it was and put the new ones in the answer's
`payload.editedArgs`.

<a id="an-edited-prompt-and-an-answer"></a>
**To edit the prompt and answer its call in one request, post the whole thread**: the edited prompt,
the call as it was streamed, and the answer in `resume[]`. The call runs, and the thread and the model have the new
text. A resume that sends the edited prompt with the call after it runs the call and leaves the prompt as it was, since
a resume reads only what follows the last answer of the model.

**A denial, or a `cancelled` answer, is refused only where the record shows that the call is not open**:

- While the thread waits on a call, with a `run_store=` and for a signed-in user, that is any call the
  thread does not wait on, except a call the request leaves open for one of the browser's own `tools`.
- At any other time (the thread is idle, its last run failed, or it has had no run), and on a mount
  with only a `step_store=`, the step store decides. It is a call that the last step snapshot of the
  thread's newest run holds a result for, other than a denial, and does not leave pending.
- With only a `run_store=`, at any time the thread does not wait, the log of the thread's last run decides,
  and then the log of each run its `parentRunId` leads back to: an answer's run names the run it answers.
  A denial is refused where the newest of those logs that names the call ends on a result for it, other than
  a denial or one that says the call was interrupted. So a call left open by a run that was stopped
  or timed out can still be denied. A denial of a call that ran is still taken where no log can show
  it: once the log is pruned, or when the thread went on with a run that does not name the one that
  ran the call.

Any other denial is taken. A denial's arguments are not compared, since it runs nothing.

A post of the whole thread whose denial is refused is refused as a whole, as one with a refused
approval is: a new prompt in it is neither read nor stored, and has to be sent again.

While a thread waits on a `run_store=`, a resume takes new arguments too. On a mount with only a
`step_store=`, and for a call that a stopped run gave back, only a post of the whole thread does: a resume that
carries `editedArgs` [runs nothing](concepts.md#conversation-persistence), for a first approval and for
one of a call that asked again.

An approval counts once: after the call has run, the same approval gets the `404`, also when it
was sent at the same moment as the first. [One approval runs a call
once](#one-approval-runs-a-call-once) says on which mounts.

**A tool can raise `ApprovalRequired` again once approved.** The call is then held again, and is
approved again the same way. If an earlier approval edited its arguments, it is held with the
edited ones where approvals are checked: the interrupt's `message` shows them, and an approval
without `editedArgs` runs them. Post the call as the server streamed it or with the edited
arguments; any other arguments get the `404`. Once the tool has run, or failed, so does another approval.

A denial arrives at the model as an ordinary **tool return** whose
`ToolReturnPart.outcome` is `"denied"` — not an error, and not a stopped run. Read
the outcome rather than the message text if your model or script reacts to
refusals.

The web component does exactly this; its
[core concepts](https://artui.github.io/agents-web-components/concepts/#server-side-tool-approval-interrupts)
describe the approval card, and
[`requestApproval`](https://artui.github.io/agents-web-components/api/) is the function that draws it.

## Asking the user a question — `ask_user`

Approval answers yes/no. When the agent needs a **typed answer** — pick one of
these options, or type something — the web component ships a built-in `ask_user`
frontend tool. It is opt-in on the client (`chat.askUser = true`); no server
setup is required, and nothing new crosses the wire (it rides the ordinary
frontend-tool path). The agent calls
`ask_user(question, options?, allow_custom?)` and the user's answer comes back as
the tool result. See the web component's
[core concepts](https://artui.github.io/agents-web-components/concepts/#asking-the-user-a-question-ask_user).

## Security note

`TOOL_GUARD` is a **UX gate**, not an authorization boundary. It asks the acting
user to confirm an action *they are already allowed to take*. It does not decide
*who* may call a tool — that is the job of your permissions (each spec's
`permissions`, the `authorize` hook, `get_user`). Enable the gate for destructive
actions a user should consciously confirm; enforce access separately.

### Which approvals are checked

A client answers a held call by posting the thread with the call in it. The server
compares that call with its own record of what it held, **only where the mount has a step
store or a run store that records the caller**:

| Caller | Mount | Approval checked against the record |
| --- | --- | --- |
| Signed in | `step_store=`, `run_store=` or both, with or without a `conversation_store=` | yes |
| Anonymous | a `step_store=` that records the caller | yes |
| Anonymous | a `step_store=` that does not record the caller | no |
| Anonymous | `run_store=` without a `step_store=` | no |
| Any | no store, or only a `conversation_store=` | no |

Where it is not checked, the server has nothing to compare with: it takes the call, its
arguments and the approval as the request states them, and the same approval sent again
runs the call again. The tool still runs as the acting user, with the permissions it checks
itself.

**A resume that answers a call has to name the run the thread waits on**, which is the thread's last
run: the one that asked, or that asked again. While a thread waits, a resume of any other run that
carries a `resume[]` entry, or a result for a waiting call, gets the `404` "no resumable run". Nothing
runs or is queued, and the call stays open for a resume of the right run. A resume of an earlier run
that answers no waiting call goes on from that run, and the thread then no longer waits. This needs a
`run_store=` and a signed-in user.

<a id="a-question-whose-run-was-killed"></a>

**A question whose run was killed can be answered all the same.** The person sees a question or an approval a moment
before the server records that the thread waits for it. If the server stops in between, the thread reads as `failed` with
the reason `interrupted`, not as waiting. A resume of that run with the answer, the approval or the denial is
taken as if the thread waited, and so is an approval or a denial in a post of the whole thread. The dead run holds the thread for up to
30 seconds more, and an answer sent meanwhile gets the `409` that names it: send it again after that. This needs a `step_store=`
that keeps the call, and for an approval beside a `run_store=` one that
[hands it to one run](#one-approval-runs-a-call-once). With a `run_store=` and a signed-in user, the model reads only one of
two resumes that answer such a question.

It does not bring back a wait that was recorded and then ended. Once the thread was cleared or deleted, or the model
replied in another run that took the wait, a late resume is not taken: the model does not read its answer, and an approval
or a denial gets the `404`. A denial counts once the model has begun to reply to it, and an approval once
[its call starts](#one-approval-runs-a-call-once). A run that failed or was killed before any of that takes nothing, and
the answer is still taken (after a killed run, once its claim has lapsed).

**A resume of a [parked run](detached-runs.md#a-run-that-parks) is checked before it starts.** Each
call it approves has to be one that run is waiting to have approved, and each call it denies has to be
one that run left open. An approval of a call that waits for a result, and either answer for one that
has already run or was never held, gets the same `404`, which names those calls in `calls`: nothing
runs, not even for the other answers in the request, nothing is queued, and the run stays parked for a
later answer. A call the resume posts is not compared, since the held one runs with the arguments the
server recorded, or with the answer's `editedArgs`. A result for a call that waits for one is not part
of this check. Any other resume follows
[its own rules](concepts.md#conversation-persistence).

To turn the check on:

- **For signed-in users**, give the mount a `step_store=` or a `run_store=`. Either one also runs
  the call once for two approvals sent at the same moment.
- **For anonymous callers**, a step store is enough only if it records them. A plain
  `step_store=DefaultStepStore` does not. Build it with `allow_anonymous=True`, which keeps
  one record for each browser session and so needs Django's session middleware:

    ```python
    def step_store(request):
        return DefaultStepStore(request, allow_anonymous=True)


    AGUIServer(registry, step_store=step_store)
    ```

    A `run_store=` adds nothing here, whatever its own `allow_anonymous=` says: an anonymous
    run is never owned through it.

### One approval runs a call once

On a mount with a `step_store=` that records the caller, the step store hands the approval to one request, which
claims it before its run starts. So of two sent at the same moment, posted or resumed, one runs
the call and the other gets the `404`. django-spec-agents' `DefaultStepStore` does this, and so does a
[`ScopedStepStore`][django_ag_ui.ScopedStepStore] around it. With a `run_store=` and a signed-in user, the thread is
handed to one answer first, and the other can get the `409` that names its run instead. What follows is so with and
without a `run_store=`, and for a [queued](detached-runs.md) run, whose worker claims the approval as it starts.

- **An answer is used up when the approved call starts**, whether the call then succeeds or fails. A
  denial is used up when the model begins to reply to it, or the run completes. A later approval of that
  call gets the `404`, so it cannot run after it was denied.
- **A run that ends before that gives the answer back**: it failed, timed out or was stopped before the
  call started. The person can then approve or deny the call again. That includes an approval whose run is
  stopped during the database write that settles it. It does not include one whose run is stopped, or
  fails, during the next write, which records that the call started: the tool has not run, but the approval
  is used up.
- **A worker that is killed gives nothing back**, so its claim lapses once the longest a run may take
  (`RUN_TIMEOUT_SECONDS`) has passed since the answer, or after 30 seconds on a mount with no such limit.
  Until then the approval gets the `404`. With a `run_store=` it first gets the `409` that names the dead run,
  while that run's hold on the thread lasts (up to 30 seconds), and only then the `404`. If a run is still on its way to the call when its claim lapses
  and another request takes the approval, the first run ends in `RUN_ERROR` without running the call.
- **Several answers in one request are taken together.** If one of them cannot be, none is, and `calls`
  names it. If a run is stopped during the first of two approved calls
  of a `sequential=True` tool, a resume with only the second approval ends in `RUN_ERROR` and one with
  both gets the `404` for the first, so post the whole thread with only the second approval.
- **A call that was given back is answered by a post of the whole thread, or by a resume of the run that asked for it**,
  not of the run that was stopped. The thread reads as idle or failed meanwhile, not as waiting. Once the thread went on
  with a run that did not answer the call and that the model replied in, the call is no longer held.
- **A call whose tool asks again** is held by the run in which it asked, so that is another approval.

Three kinds of mount do not have all of this:

- **A `run_store=` without a `step_store=`** hands the thread to one answer, so an approval runs its call once. Nothing
  there records whether a call started, so a run that is stopped or fails gives no approval back: each one it was sent
  gets the `404`, and the person has to ask again.
- **A step store of your own without `claim_approval`, `release_approval` and `settle_approval`**, the
  methods of django-spec-agents' `ApprovalClaiming`. Two approvals sent at the same moment both run the
  call there, and a resume can approve a call that was denied. A resume of a call that already ran, or
  failed, still gets the `404`, as the step store's record of the call shows it. Beside a `run_store=`, two approvals
  still run the call once, and a run that ends gives none back, so an approval that a killed run asked for gets the `404`. A store with those three
  but without `reopen_approval` has the rules above, except that an approval whose run is stopped while it
  is being settled is used up.
- **An anonymous caller whose step store records nothing.** The approval is taken as it was sent, each
  time it is sent.

### How long a record counts

A record counts only while the store keeps it. A mount with a run store and no step store
reads the held call from the run's log, so pruning that log ends the check's proof, and the
approval gets a `404`. For a call held again after an approval, that takes the log of the run
that made the call and of each run that approved it since. On such a mount, a call that 0.125.0
left held a second time still gets the `404`, since the log it kept of the run that approved the
call does not name the run before it: the call can only be denied, or asked for again.

**A call held before 0.125.0 on a mount with a step store and no run store can no longer be
approved**, nor can one held for an anonymous caller whose step store records them: the older
version did not record what the run was waiting on. The approval gets a `404`, and the
person has to ask again. A run parked in a run store is not affected.

After an upgrade from 0.137.0, a denial it was still answering can be approved, where a hard kill
stopped its process during the model's reply to it, on a mount with a run store.
