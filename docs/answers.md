# Answers

An **answer** is a one-click explanation of one thing in your app: "explain this event",
"summarise this invoice". The user never types a prompt. The server owns the prompt, the
tools and the context; the client names a skill and a subject id, and gets back either the
answer already stored for it or a new run's AG-UI event stream.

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

- **`GET answers/<skill>/?subject=<id>`** answers
  `200 {"thread_id", "status", "text", "generated_at"}` for the current answer, or 404.
  `status` is `"done"` (the last assistant message is `text`; `generated_at` is when the
  run's last event was logged, `null` once the log is pruned) or `"running"`.
- **`POST answers/<skill>/`** with `{"subject": "<id>", "regenerate": false}` answers the
  stored answer, as the GET does, when it is current. Otherwise it streams a new run's
  AG-UI events. While the answer runs, a POST answers 409 with its `thread_id`.
- **`GET threads/<thread_id>/events/`** follows a running answer, as on an
  `AGUIServer` (see [Detached and headless runs](detached-runs.md)).

`regenerate: true` deletes the stored answer and runs it again under the same key.

## The key

An answer's thread id is derived on the server:

```text
"ans-" + sha256(json([owner_id, skill, prompt revision, subject id, version]))[:40]
```

- **The owner** keeps two users off one thread id in the run store, the step log and the
  `events/` replay: answers are per user. Another user's GET is a 404, and their POST never
  waits on your run.
- **The prompt revision** is a hash of the skill's prompt, so editing the prompt makes
  every stored answer of that skill stale.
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

`throttle=` applies to every POST, since each one may be a paid run; a GET is never
throttled.

## What it refuses

- **`run_store=` and `conversation_store=` are required**: the first gives one run per
  answer (the 409) and the `events/` replay, the second holds the answer.
- **Requests must be authenticated**: an answer belongs to its owner.
- **`connectors=`, `step_store=` and `firing_queue=` are refused at construction.**
  Every connector call asks the user's approval, so the run would park on it, and this
  mount has no `resume/` route to answer it. A step store exists to resume and fork runs,
  and this mount serves neither. A firing queue hands a run to a worker to start later,
  and an answer is started by its POST. The `events/` replay needs only the run store.
