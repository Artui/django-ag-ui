# Routines

A **routine** is a stored prompt for one agent, a schedule and the user it runs for:
"every weekday at 8, run the triage prompt and tell me what is overdue". It can also run
[as a named agent](#a-routine-that-runs-as-a-named-agent). The routine
itself is django-spec-agents' (`django_spec_agents.routines`): its abstract model, its
policy, the sweep that fires it and the spec a firing runs. This package serves the
**editor** for the routines of one agent mount, and announces a routine saved during a
run so an open routines panel refreshes.

Routines need the `[specs]` extra (`pip install "django-ag-ui[specs]"`): the editor
speaks the kernel's `NotPermitted`, so a mount without the extra refuses `routine_model=`
with an `ImportError` naming it.

Hand `AGUIServer` the model and an `id`, which names the mount every routine it serves
runs on:

```python
from django_ag_ui import AGUIServer

agent = AGUIServer(registry, id="helper", routine_model=Routine, run_store=...)
```

`routine_model` takes an `AbstractRoutine` subclass whose `routine_policy()` returns a
`RoutinePolicy` (`visible`, `can_write`, `can_run`, `new_routine`); a model without one,
or a mount without `id=`, is refused at construction. The policy may also have a
[`before_run_now`](#know-who-pressed-run-now), which only this package calls. Firings themselves are
django-spec-agents': the project schedules `run_due_routines`, which enqueues the firing
spec on the model's `routine_sweep()` queue, and each firing runs headless into a fresh
thread owned by the routine's `requester`, the person it runs for, through the mount's
[headless runner](detached-runs.md).

!!! warning "Upgrading to 0.118.0"
    django-spec-agents 0.60.0 renamed a routine's `principal` to `requester` and added
    `actor`. Your project owes a migration written by hand, since `makemigrations` would drop
    `principal` and whom each routine runs as, and `can_run` now takes a chain. Follow
    [its upgrade notes](https://artui.github.io/django-spec-agents/routines/#upgrading-from-059).

## The editor endpoints

!!! info "The contract"
    The wire shape is the web component's [routines contract](https://artui.github.io/agents-web-components/contract/routines/). django-ag-ui is one server
    that conforms to it ([its profile](https://artui.github.io/agents-web-components/contract/django-ag-ui-profile/)); this section covers what
    django-ag-ui adds and how to configure it.

| Route | Name | Methods |
| --- | --- | --- |
| `routines/` | `routines` | `GET` the list, `POST` a new routine (`201`) |
| `routines/<id>/` | `routine` | `PUT` replace it, `PATCH {"enabled": bool}` pause or resume, `DELETE` it (`204`) |
| `routines/<id>/run/` | `routine_run` | `POST` fire it now (`202 {"runId", "threadId"}`) |
| `routines/<id>/runs/` | `routine_runs` | `GET` its firings, newest first |

**Which routines it serves.** Those whose requester is the caller, whose `agent_id` is
the mount's `id`, and that the policy's `can_write` admits, and
[the standing duties](#a-routine-that-runs-as-a-named-agent) the caller may write. Any other
id is a `404`, whichever rule left it out (only a [delete](#deleting-a-routine) tells a
refused write apart): a teammate's routine the policy lets the caller see is not the caller's to edit,
and one on another mount is that mount's. A create always runs as the caller on this
mount's agent; an `agentId` in the body is ignored.

**A routine on the wire** is `{"id", "name", "agentId", "prompt", "schedule",
"timezone", "enabled", "pausedReason", "nextFireAt", "preapprovedTools", "lastRunId",
"lastThreadId", "actor", "standingDuty", "canOpenThread"}`, where `preapprovedTools` is
`[{"name", "destructive"}]`, each flag as pinned when the tool was granted, and the last three
are about [named agents](#a-routine-that-runs-as-a-named-agent). A write sends `{"name", "prompt", "schedule",
"timezone", "preapprovedTools", "enabled", "confirmDestructive"}`; `schedule` is the
closed vocabulary `{"kind": "weekly", "weekdays": [0-6], "at": "HH:MM"}` or
`{"kind": "interval", "every_hours": N}`, and `preapprovedTools` is a list of names.

The list's `GET` also returns `grantable`, `[{"name", "destructive"}]` for each server
tool a routine on this mount may be granted, so an editor knows which grants need the
confirmation below before it submits, and `"canDelete": true`, which tells the web
component to offer [Delete](#deleting-a-routine).

### A destructive grant is confirmed by name

A pre-approved tool runs in a firing without parking for approval, and a destructive
one does so unasked. So a `POST` or `PUT` whose grant holds a destructive tool is
refused with a `409` unless `confirmDestructive` names every destructive tool in it:

```json
{"error": "Granting drop_table lets each firing run a destructive tool unasked: ...",
 "destructive": ["drop_table"]}
```

Nothing is saved. Every write that sets the grant names them again, as the agent's own
`create_routine` and `update_routine` cards name every destructive grant on every edit:
this is the editor's form of that card. A tool keeps the flag it was pinned with, so one
granted while harmless and declared destructive later is still recorded harmless and its
call parks. `PATCH {"enabled": true}` resumes a routine with the grant it already holds,
so it needs no confirmation.

### A routine that runs as a named agent

A routine's `actor` is the handle of a
[named agent](https://artui.github.io/django-spec-agents/routines/#a-routine-as-a-named-agent),
or `""`. With an actor and a requester, each firing acts as the agent on behalf of the person.
With an actor and no requester it is a **standing duty**: the agent alone, within its charter.

The model names its agents in `named_agent_model()`, and the mount needs `inbound_queue=`,
which keeps the bounds of a thread that acts as a chain:

```python
agent = AGUIServer(
    registry,
    id="helper",
    routine_model=Routine,
    conversation_store=DefaultConversationStore(),
    run_store=DefaultRunStore(),
    step_store=DefaultStepStore,
    inbound_queue=DefaultInboundQueue(),
)
```

Every run of the firing's thread, a person's later turn included, acts as the same chain, looked
up again each time; it is not offered the [routine tools](#let-the-agent-write-routines). The
mount needs no `work_items=` for that. One that has both must name the same model in both
`named_agent_model()`s, or it is refused at construction.

The chain is kept on the thread, so a run of a deleted one would act as the person alone:

- **An answer to a call a deleted thread parked runs nothing**, whichever firing it was. It is a
  `404`, or a `409` where the row went without the store's `delete`, as on
  [any mount with `inbound_queue=`](detached-runs.md#child-sessions).
- **A turn on the deleted thread of the routine's last firing is a `409`.** The thread of an earlier
  firing is not known as one after it is deleted: a turn its owner then sends to that id starts an
  ordinary conversation of their own.

- **Who sees a duty is django-spec-agents' rule, not the editor's**: the agent's steward, whatever
  `visible` and `can_write` answer, until your policy sets `decides_standing_duties = True` and
  answers for duties itself.
- **`actor` and `standingDuty` are read only.** A write that sends them changes neither, and one
  that edits a duty leaves it without a requester. Set them in your own code or admin.
- **`canOpenThread` is whether the firings' threads are the caller's.** A duty's threads are its
  agent's steward's. When your policy lets someone else run the duty, they see that it fired and
  its `state` and `outcome`, but the thread is a `404` to them, its times are `null`, and its approvals go to
  the steward. A page should not link `lastThreadId`, or a run's `threadId`, for them.

### Run now and recent runs

`run/` enqueues the firing spec on the model's `routine_sweep()` queue, as the sweep
does, into a fresh thread, and records it as the routine's last firing. It is a `409`
when the model has no sweep, when the last firing is still pending or its thread still
waits on a person (`thread_waits`), or when `authorize_firing` refuses: the policy's `can_run`
says no, or the actor or the requester may not act now, with the reason in `error`. The firing is
enqueued as the owner of its thread, whoever pressed the button. A refusal the
queue raises is a `403`. Two clicks at once cannot fire it twice: the checks run again
on the row, locked for the write. `run/` does not look at `enabled`: **run now fires a
paused routine once; it stays paused.**

`runs/` lists `{"runId", "threadId", "state", "outcome", "startedAt", "finishedAt"}` for each firing,
newest first. The routine records only its last firing, so that one leads with its run id
and its `state`, the queue's `pending`, `lapsed` or `finished`, even before its thread
exists; `state` is left out when the queue cannot say. The earlier ones come from the
conversation store: each thread among the caller's newest `thread_list_limit` whose
conversation names the routine, without `runId`, `state` or `outcome`, since the queue's id is not
kept past the next firing.

The newest firing has an `outcome` too, once its `state` is `finished` and your queue can say how
it ended. **Opt in by adding an `outcome` method to your queue**: copy it from
[Queuing a headless run](https://artui.github.io/django-spec-agents/spec-tools/background-runs/#queuing-a-headless-run).
A firing that failed otherwise reads the same as one that worked.

| `outcome` | The firing |
| --- | --- |
| `completed` | ended with an answer |
| `error` | failed, also before it had a thread |
| `cancelled` | was cancelled |
| `timed_out` | ran out of time |
| `waiting` | stopped for a person, and its thread still waits |

The key is absent when the queue has no such method or answers `None`, and once a firing that waited
has been answered: what the thread does after that is not the firing's outcome. `waiting` relies on
your model's `thread_waits`, so a model that keeps the default, which is always false, never sends it.

The times are ISO 8601, read from the mount's [`step_store`](step-persistence.md), which
every mount that fires routines has. `startedAt` is when the first run recorded in the
firing's thread started: the firing itself, whatever a person asked there later.
`finishedAt` is when that run ended, and is given for the newest firing only; one that
parked for approval ended when it began to wait. A time the store does not hold is `null`,
as for a firing no worker has taken up yet: no other date stands in for it. However many
firings are listed, the times take two reads of the store.

### Know who pressed run now

`can_run` is asked for a scheduled firing and for run now alike, and gets no request. To tell a
person's run now apart, add a `before_run_now` method to your policy. It is optional: a policy
without it behaves as before.

```python
from django.http import HttpRequest
from django_spec_agents.routines import RoutineFiringRefusedError, RoutinePolicy


class TeamRoutinePolicy(RoutinePolicy[Routine]):
    ...  # visible, can_write, can_run and new_routine

    def before_run_now(self, request: HttpRequest, routine: Routine, thread_id: str) -> None:
        if runs_left_today(request.user) == 0:
            raise RoutineFiringRefusedError("You have no runs left today.")
        ManualRun.objects.create(routine=routine, thread_id=thread_id, pressed_by=request.user)
```

`ManualRun` and `runs_left_today` are yours. `thread_id` is the conversation the firing will run
in, the `threadId` of the `202`. There is no run id yet: the `202` carries it, and the routine
keeps it as `last_run_id`.

- **When it runs.** Once for each `POST routines/<id>/run/` that passed every check above, `can_run`
  included, just before the firing is enqueued. A scheduled firing never calls it, nor does
  any other route. It is a plain `def`: an `async def` is refused at construction, and one
  behind a plain wrapper when it is called, where nothing is enqueued. Any other return value is ignored.
- **It is inside the transaction that fires the routine**, on the default database, and
  `routine` is the row locked for it. Keep it quick, and do outside work, such as an email or a
  call to another service, in `transaction.on_commit`.
- **To refuse, raise `RoutineFiringRefusedError`**: a `409` with its text in `error`.
  Nothing is enqueued, and what the method wrote before is rolled back. Any other
  exception rolls back too and is answered as elsewhere in the editor: a `PermissionDenied` is
  a `403`, and one the editor does not know is raised.
- **What it writes is kept only if the firing is.** When the enqueue or the save after it fails,
  its writes to the default database are rolled back. The queued firing is rolled back with them
  only if your queue keeps it in that database, or sends it on that database's commit, as
  django-spec-agents asks of a queue. Any other queue may already have sent it, and its worker may
  start before the method's writes can be read.

### Deleting a routine

`DELETE routines/<id>/`, with no body, removes the routine and answers `204`. **The
conversations its firings started are kept**, and
[name no routine](#a-firings-thread-names-its-routine) from then on.

It is a `409` while the last firing is still pending or its thread still waits on a person,
as for run now, checked on the row locked for the write; delete it once the firing has
ended. Unlike run now it needs no sweep and does not ask `can_run`, so a routine that may no
longer run can still be removed. A routine of the caller's own on this mount, or a duty they
see, that they may not write is a `403`, where the other routes answer `404`; anyone else's, one on
another mount and one already gone are a `404`.

A sweep that found the routine due just before it was deleted fires nothing for it: that
routine is logged and counted under the sweep's `failed`, and the others fire.

### Errors

A broken rule (a name, prompt or timezone, a schedule outside the vocabulary, a tool the
mount does not offer, the routine cap) is a `400`; a write `can_write` refuses a `403`;
each `{"error": "..."}`. A write with a body must be `application/json` (else `415`). Authentication
follows the mount's policy, and like the skill editor the routines editor is
CSRF-checked unless `csrf_exempt=True` is passed explicitly.

A `400` also says which field broke which rule, so a page can put the message beside the field, in
its own words or language:

```json
{"error": "...", "field": "name", "code": "name_too_long", "params": {"limit": 120}}
```

| Key | What it holds |
| --- | --- |
| `error` | the message, always there |
| `field` | the key of the write at fault, such as `preapprovedTools`, or `agentId`, which no write sends, when the mount's own agent id is blank or too long; absent where no one field is, as for the routine cap |
| `code` | the rule: one of django-spec-agents' [refusal codes](https://artui.github.io/django-spec-agents/routines/#wording-a-refusal-yourself), or one of the editor's own below |
| `params` | the values a message of your own needs, such as `limit`; absent when there are none |

The editor's own codes are for a value of the wrong JSON type: `name_malformed`,
`prompt_malformed`, `timezone_malformed`, `enabled_malformed`, `tool_names_malformed` (for
`preapprovedTools` or `confirmDestructive`) and `body_malformed`, which names no field. A later
release may add a code, so show `error` for one you do not know. An `InvalidRoutineError` your own
policy raises sends `field`, `code` and `params` as you gave them, and `error` alone without them.

### What can be granted

The editor has no run, so it lists the tools the mount's own sources declare: the
`@tool` registry, a bridged `mcp_server`, and `service_specs`. It pins each through the
same `ToolGuard` the run uses, so `TOOL_GUARD`'s `EXEMPT` and `REQUIRE_APPROVAL` decide
here too. A tool attached through `toolsets=`, `capabilities=` or an `agent_factory`
cannot be granted from the editor; the agent's own `create_routine` tool, which sees the
run's tools, can grant it. A routine already holding such a grant keeps it through the
editor: a resume or a replace naming it again keeps its pinned flag, and a destructive one
is still named in `confirmDestructive`.

## Let the agent write routines

`routine_authoring=True` offers the agent django-spec-agents' routine tools, so a person can
ask for "every weekday at 8, tell me what is overdue" in the chat. It is off by default:

```python
from django_ag_ui import AGUIServer
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore

agent = AGUIServer(
    registry,
    id="helper",
    routine_model=Routine,
    routine_authoring=True,
    conversation_store=DefaultConversationStore(),
    run_store=DefaultRunStore(),
    step_store=DefaultStepStore,
)
```

The run gets `list_routines`, `create_routine`, `update_routine` and `pause_routine`. They
are built for each run, for its own user, with the mount's `id` and the guard the editor
pins grants through: each person lists and changes only the routines the editor shows them, and
a routine created here runs on this mount's agent.

**Every write asks.** The three writes wait for the person's approval on a card that says
what will be saved, whether or not [`TOOL_GUARD`](configuration.md#tool_guard) is enabled
and whatever it exempts. The mount's `capabilities/` therefore declares `humanInTheLoop`.
The card is in English; [`routine_card_text=`](#word-the-approval-card) words it yourself.

**Only a run a person started has the tools.** A write needs somebody to ask, so the model
either has them or is never offered them:

| Run | Offered |
| --- | --- |
| A chat turn, a `resume/` or a `fork/` from the browser | yes |
| The same turn detached, or [queued for a worker](queued-runs.md#a-detached-browser-start) | yes: the call parks until the person answers |
| A person's later turn in a firing's thread | yes, unless the routine has an `actor` |
| A routine's firing | no |
| A run an `AGUIHeadlessRunner` starts, in process or through a queue, and one its `answers=` resumes | no |
| A child session's runs, its continuations included | no |
| A person's own turn in a child session's thread | no |
| A `fork/` of a child session's thread, and the turns after it | yes: the fork is a thread of the person's own |
| An [`AnswersServer`](answers.md) run | no: that server refuses the setting |

A person who joins a child session's thread is there to ask, and still has no routine tools:
a routine made there would fire on its own, outside the tools and the budget the child
was given. They ask in a thread of their own, and a fork of the child's thread is one: the
fork has no parent session, and none of the tool and budget limits the child ran under. A
child's own thread becomes an ordinary one in the same way when its parent thread is deleted.

The setting needs `routine_model=`, and is refused at construction without it, or on a mount
whose registry, `mcp_server`, `service_specs` or `toolsets=` already has a tool of one of the
four names: drop a wrapper of your own that composed these tools. A tool the page posts under
one of the names is offered in its place. The run's request is read from
`deps.call_context["request"]`, which the default deps carry; a `deps_factory=` that leaves it
out fails the run with `ImproperlyConfigured`. An agent an `agent_factory=` builds gets the
tools too. A [guide](guides.md) may name them in `tools=`, and is offered only in the runs
that have them.

[`tools/`](concepts.md#tool-metadata-catalog) lists the four, with a name for each weekday in the
language of the request, so an approval card can show Monday where the call sends `0`. It lists them
for every caller it answers, since each of them is offered the tools in a chat of their own. It
cannot tell which thread the caller is in, so it lists them in a child session's thread too. When
your `routine_policy()` raises, the error is logged and `tools/` answers without the four.

### Word the approval card

`routine_card_text=` takes a function that words the card of a create, an update and a pause, in
the person's language or in your own terms. It gets a django-spec-agents `RoutineCard` and returns
the text, which the interrupt carries as its `x-confirm`:

```python
from django_ag_ui import AGUIServer
from django_spec_agents.routines import RoutineCard


def word_card(card: RoutineCard) -> str:
    routine, draft = card.routine, card.draft
    whom = " for ".join(str(who) for who in (routine.actor, routine.requester) if who)
    if draft is None:
        return f"Stop {routine.name!r}, which runs as {whom}, until you turn it on again?"
    what = f"Create {draft.name!r}"
    if card.operation == "update":
        what = f"Replace {routine.name!r} (id {routine.pk}) with {draft.name!r}"
    tools = [f"{t.name} (DESTRUCTIVE)" if t.destructive else t.name for t in card.grant or ()]
    return "\n".join(
        [
            f"{what}, running as {whom}?",
            f"It will be told: {draft.prompt}",
            f"When: {describe_schedule(draft.schedule)}, {draft.timezone}",
            f"Without asking you, it may call: {', '.join(tools) or 'nothing'}",
            f"Turned on: {'yes' if draft.enabled else 'no'}",
        ]
    )


agent = AGUIServer(
    registry,
    id="helper",
    routine_model=Routine,
    routine_authoring=True,
    routine_card_text=word_card,
)
```

`describe_schedule` is yours: the schedule is a `WeeklySchedule` or an `IntervalSchedule`.

| `RoutineCard` | |
| --- | --- |
| `operation` | `"create"`, `"update"` or `"pause"` |
| `routine` | The routine as it stands. For a create it is unsaved and holds only whom it runs as |
| `draft` | What the approval writes, cleaned; `None` for a pause |
| `grant` | The pre-approved tools, each with a `name` and its `destructive` flag; `None` for a pause |
| `default_text` | The card without the setting, for a function that only adds to it |

**The card is all the person consents to**, and nothing checks that yours is complete. It must
still say:

- for an update or a pause, which routine it is: `routine.name`, not only the draft's new name,
  since the model chose it;
- whom the routine runs as: `routine.requester`, and `routine.actor` when it runs as a named agent;
- every pre-approved tool in `grant`, with a destructive one named as such, since a firing calls it
  without asking;
- the prompt and the schedule with its timezone, and for an update whether the routine is enabled.

The function is a plain `def`. It is called once per card, off the event loop, so it may query. If
it raises, or returns anything but a non-empty `str`, the call fails: nobody is asked and nothing
is written. Left unset, the card has the default text. The setting needs `routine_authoring=True`
and is refused at construction without it.

## A firing's thread names its routine

On a mount with `routine_model=`, each row of `GET <mount>threads/` carries `routine`:
`{"id", "name"}` when a firing of one of the caller's routines on this mount started the
thread, or a standing duty of an agent they steward, else `null`. A firing saves its routine's id on the thread's conversation
(django-spec-agents' `ConversationMeta.routine_id`), and later runs of the thread keep it,
so every firing's thread is named, not only the newest. The names come from one query on
the routine model per page; a routine since deleted, or another user's, names nothing. A
mount without routines sends `null` on every row.

## Refreshing an open panel

When the agent's routine tools (`routine_authoring=True`) write a routine during a run, an
approved create, update or pause, the stream carries the
[`ag_ui.invalidate`](invalidation.md) CUSTOM event with the keys `routines` and
`routines/<id>` and the reason `routine_saved`, once the write commits. The web component
re-dispatches it as the DOM `ag-ui-invalidate` event; a routines panel listening for the
`routines` key refetches. A write through the editor's own endpoints is not a run and
sends nothing: the panel that made it already has the answer.

The event comes from those tools, not from the save. A tool of yours that saves a routine
row itself sends nothing unless it publishes the same event, from the thread that writes,
once the write commits:

```python
from django.db import transaction
from django_ag_ui import ROUTINES_KEY, publish_invalidation


def rename_routine(routine: MyRoutine, name: str) -> None:
    with transaction.atomic():
        routine.name = name
        routine.save(update_fields=["name"])
        key = f"{ROUTINES_KEY}/{routine.pk}"
        transaction.on_commit(
            lambda: publish_invalidation(ROUTINES_KEY, key, reason="routine_saved")
        )
```

## Reference

[`RoutineEditorView`][django_ag_ui.routines.routine_editor_view.RoutineEditorView] is on the
[API page](api.md).
