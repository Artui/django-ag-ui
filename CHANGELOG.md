# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.152.0] — 2027-01-01

### Added

- **A mount can list its named agents, and let people create and edit them.** `AGUIServer(named_agents=NamedAgent)` serves
  `named-agents/`, the agents of your `AbstractNamedAgent` model that run on this mount and that the policy's `visible`
  shows. Add `named_agent_editor=True` and those whom `can_write` admits change an agent's name, description and instructions, turn
  it on and off, and answer for one whose steward left. Creating needs the policy's `new_agent`, and limits its `can_set_limits`.
  Everyone who sees an agent reads its instructions; only its limits are kept to those who may write it, also where
  the reason it was paused quotes one. **Opt in**: a mount without `named_agents=` is unchanged. The steward is shown by full name,
  else by user name, which may be an email address: a `steward_name(request, agent)` on the policy says
  something else. A `row_extras(request, agent)` adds keys of your own to an agent's row, each with an underscore in its name. The [agents directory](https://artui.github.io/django-ag-ui/agents-directory/)
  gives the address as `named_agents_url`, and the capabilities document names the surface `named-agents`. No element of
  agents-web-components reads it yet. See [Named agents](https://artui.github.io/django-ag-ui/named-agents/).

### Changed

- **Breaking, if you have a named agent model: this release needs django-spec-agents 0.83.0, which calls the person who
  answers for an agent its steward, no longer its sponsor.** Rename the model's `sponsor` to `steward` and the policy's
  `sponsor_valid` to `steward_valid`, run `makemigrations`, and answer `y` when it asks whether the field was renamed. **Check
  that the migration has a `RenameField`**: one that removes the column loses who answers for every agent. No old name works.
  The threads of a standing duty are now read through `steward` here too, so **django-ag-ui 0.118.0 to 0.151.0 fail beside
  django-spec-agents 0.83.0** where routines run as named agents: upgrade both together, or hold django-spec-agents below
  0.83.0 until you do. Without a named agent model, nothing is owed. See
  [Coming from sponsor](https://artui.github.io/django-spec-agents/named-agents/#coming-from-sponsor).

## [0.151.0] — 2027-01-01

### Added

- **The mention menu shows a named agent's name and its description, and finds it by name or handle.**
  `agent_mention_source` showed and searched the handle only. A match now has `shown_name()` as its
  label and the agent's `description`, its id stays the handle, and agents are listed by name. Where
  two names read the same, the handle stands beside each. The run's agent is told the name, quoted, with the
  handle it hands work to. An agent without a name or a description reads as before. **Nothing is owed.** If a
  page or a test of yours reads a match's `label` as the handle, read its `id`. If you override
  `shown_name()` to read a related row, select that row in your policy's `visible`, or each search
  costs a query per agent. See [Agents under `@`](https://artui.github.io/django-ag-ui/mentions/#agents-under).
- **The receipt and the report of a handed-over task carry the agent's name**, for an agent whose name says more than its
  handle. The receipt that `delegate_to` answers has `shown_name` beside `handle`, and the report's `task` metadata has
  `agentHandle` and `shownName`. `agentName` is still the id of the mount that ran the task. An agent without such a name has
  none of these keys. **Nothing is owed.** See
  [A message no user wrote says where it came from](https://artui.github.io/django-ag-ui/detached-runs/#a-message-no-user-wrote-says-where-it-came-from).
- **`agent_mention_source(find=...)` orders and searches the agents your way**, for a customer with many.
  `find(request, query, agents)` answers which of the visible, enabled agents match, best first. The
  policy still decides who is listed. See
  [Order and search](https://artui.github.io/django-ag-ui/mentions/#order-and-search).
- **A person can read a skill they may use and not change.** `GET skills/editor/?include=readonly` adds to the editor's list the
  skills that the policy's `visible` shows and its `can_write` does not admit, each with `"editable": false`. Every write
  to one is still a `404`, and a request without the parameter is answered as before, so an older page offers no edit
  that fails. **Check your `visible`**: whoever it shows a skill to can now read the whole text of it, where the editor sent
  it only to those who may write it. See
  [Skills the caller may only read](https://artui.github.io/django-ag-ui/user-skills/#skills-the-caller-may-only-read).
- **A skill and a widget can say who manages them.** Where the policy has a `managed` method that answers
  `Managed(by="Northwind")`, the skill's entries in the editor and in the catalog, and the widget's row and fetch, carry
  `"managed": {"by": "Northwind"}`. `Managed` also takes a `reason`, a `link` (`ManagedLink(url, label)`, an absolute `http` or
  `https` address) and `custom`, your own keys as JSON values, and each is served where it is given and can be shown. **Whoever
  sees the row can read all of them**, `custom` too. It is a label: `can_write` still decides every write. A policy without
  the method needs no change, and one that raises costs only the label. An editor page of your own gets the same answer from
  django-spec-agents' `who_manages(policy, request, row)`. See
  [Who manages a skill](https://artui.github.io/django-ag-ui/user-skills/#who-manages-a-skill).
- **"Always allow" can be offered for reading tools only. Opt in: add `can_always_allow_tool` to your connector
  policy.** django-spec-agents 0.80.0 brought the method and said that it has no effect here until a release of
  django-ag-ui passes it on. This is that release: runs, the connector editor and the approval card now ask
  `can_always_allow_tool(request, connector, tool)` in place of `can_always_allow`. If your policy already has the
  method, it decides from this upgrade on, so read it again first. The editor's test and the card ask about the
  tool as the server lists it now, so a first review offers the choice before anything is approved, and a tool approved as
  reading that now writes is not offered it. A save that always allows a tool anew is judged by what the server says
  during the save, after `unavailable_reason`; a refusal is a `403` on `tools` and stores nothing. An always-allow
  stored earlier that the method does not admit asks again, and a save that sends it back is refused until it is
  sent with `alwaysAllowed: false`. A policy without the method is asked as before. See
  [Always allow for reading tools only](https://artui.github.io/django-ag-ui/connectors/#always-allow-for-reading-tools-only).

### Changed

- **A mount whose headless runs could never work no longer starts.** It is one on a `ScopedConversationStore`, not a
  subclass of it, over the `DjangoSessionConversationStore`, used by an `AGUIHeadlessRunner` or with `firing_queue=`, that does not
  override `headless_request`. Each headless run of it failed, since its request has no session. **If yours is
  refused**, use a store that writes to a model, such as `DefaultConversationStore`, or override
  `headless_request` to give the request a session. The same store without the scope was refused already. See
  [Detached runs](https://artui.github.io/django-ag-ui/detached-runs/).
- **`can_mention` is asked about fewer agents.** A search asks only about those that match, until it has
  50, and a run only about those the conversation mentions. Both asked about every visible agent.
- **The mount's wrapper of your skill policy passes every optional method on**, also one that a later django-spec-agents
  adds, and has none that your policy lacks. It named each one before, and answered `None` for a missing one.

### Fixed

- **An `async def can_mention` no longer lets everyone mention every visible agent.** The policy's method
  is sync, and the coroutine an `async def` returns counted as a yes. It is now a no, so such a
  policy lists nobody: make the method a plain `def`.
- **The stream of a cancelled answer says that it was cancelled.** An answer that was cancelled, or that passed
  `RUN_TIMEOUT_SECONDS`, ended its stream with a bare `RUN_FINISHED`, so someone who followed it from another tab saw the cut
  text as a finished answer. The event now carries `"outcome": {"type": "cancelled"}`, live and replayed. So does a cancelled
  headless run, such as a routine's or a child thread's, whether it was started, queued for a worker or resumed. Pydantic AI
  sends the outcome only to a client that declared AG-UI 1.0, and the input of these runs, which the server builds, declared
  nothing. A finished run ends as before, except that a headless run that leaves calls for a client to execute now also names them
  in `pendingToolCallIds`. A run a browser starts is unchanged: it goes by what that browser declared. Every release of
  agents-web-components accepts the new ending. If you follow these runs with a client of your own on `@ag-ui/client`, it must be
  1.0 or later: 0.0.x refuses the `cancelled` outcome. See
  [Detached answers](https://artui.github.io/django-ag-ui/answers/#detached-answers) and
  [Cancel a run](https://artui.github.io/django-ag-ui/detached-runs/#cancel-a-run).
- **A yes or no method of a skill or widget policy written as `async def` no longer counts as a yes.** The coroutine was never
  awaited, and being truthy it offered a write, a move or a mode, and let `DELETE widgets/<id>/` through for everyone who
  saw the widget. `can_write`, `allows_shared_snapshot` and `keeps_viewer` now count as a no then. **If one of yours is
  `async def`, make it a plain method**, or nobody may write.
- **An error in a policy no longer ends a run about a saved widget.** To decide whether to offer `update_widget`, a run asks
  the policy's `visible` and `can_write`, and any error but `PermissionDenied` from them failed the whole run. It is a no now: the run
  goes on without the tool, and a warning names the widget and the error's type.
- **An `async` `can_write` or `can_always_allow` on a connector policy no longer counts as a yes.** Both methods are
  sync, and the coroutine that an `async def` returns is truthy, so the editor, the list, the sign-in of a shared
  credential and a run's `editable` and `canAlwaysAllow` took it for a yes. Now it is a no. If a policy of yours has
  one of them as `async def`, make it a plain `def`: until then nobody may edit a connector, or always allow a tool.
- **A conversation whose page met its limit is no longer listed as waiting.** When the page stored the last results with
  `PATCH threads/<id>/`, the thread of a detached run stayed `waiting` in `threads/`, with an `interrupts` entry for each call,
  though nobody had anything to answer. Now a call whose result is stored leaves the list, and with none left the thread is
  `idle`. `stopped` on the thread, the same post sent again and a resume of that run work as before, and of two resumes
  one runs. With `DefaultRunStore` you owe nothing. A run store of your own needs django-spec-agents' optional
  `settle_waiting`, and without it the thread is listed as before. A thread that was stored before you upgrade stays listed
  until its next run. See
  [A run that met the page's limit](https://artui.github.io/django-ag-ui/concepts/#a-run-that-met-the-pages-limit).
- **A conversation deleted while the agent answers stays deleted.** The run's next save made it anew, with all its messages.
  Now a run saves a thread that was there when it was started, or that it has saved itself, only if it still exists. That holds
  for a run that ends, fails, is cancelled, resumes another or runs detached, and for an answer of an `AnswersServer` that is
  deleted while it is written again. A queued run whose thread is deleted before a worker takes it up asks no model and ends as
  `cancelled`; a queued answer to an approval there used to fail the job with a `LookupError`. The `prepare=` of
  `DjangoAGUIView.start_headless` may return a third value, whether the thread is stored; with two it is not known to
  be, and you owe nothing. A new thread and a fork are stored as before,
  and a rename or an edit meanwhile costs a run nothing. A run that ends on an approval or a question after the delete
  leaves no wait, so an answer to it is a `404`. You owe nothing with `DefaultConversationStore`, or a
  `ScopedConversationStore` over it. **If you wrap it in a class that
  forwards the rest with `__getattr__`, define `save_existing` there too**: most saves of a run now go through that, past your
  `save`, and what yours did, such as redacting a text, is not done. A subclass of `DefaultConversationStore` that overrides
  only `save` still has each save of a run go through it, and a deleted thread comes back there until it overrides
  `save_existing` too. A conversation store of your own without `save_existing`
  is used as before, and a deleted thread still comes back there. To change that, give it the method, as
  django-spec-agents' `ConditionalConversationStore` describes, or a `ModelConversationStore` the `_store_existing` hook. Three things are left: a headless
  start given `parent=`, `lineage=` or `routine_id=`, or the enqueue of one, stores a thread that is deleted as it is linked
  anew, without its old messages, and the run saves into it; a run that an
  earlier release queued still makes a thread anew that was deleted in the queue, and a live run's log and step snapshots outlive
  the thread. See
  [A thread deleted during a run](https://artui.github.io/django-ag-ui/stored-threads/#a-thread-deleted-during-a-run).
- **Storing that a run met the page's limit no longer overwrites another write.** A run that saved, a delete, or an edit of
  yours between the last read and the save of `PATCH threads/<id>/` was lost until that run's next save. With
  a store that has `save_existing` the post is now judged again by the thread as it is, so it is stored beside your edit, or
  refused with the `409` or `404` that it already had. Linking a headless run's thread to its parent, lineage or
  routine no longer undoes an edit or an unlink made at that moment either, and does not put back the messages of a
  thread deleted then, though it may store that thread anew, empty. If the thread changes at each of three tries to
  link it, the start fails with a `RuntimeError` and no link is written.
- **A page can go on from a headless run that was queued on a mount with `inbound_queue=`, also once another run has saved its
  thread.** That resume was a `500`. While 0.150.0 and 0.151.0 processes run side by side, a 0.150.0 process that
  resumes a headless run which 0.151.0 queued on a stored thread, after another run saved that thread, fails with a
  `KeyError: 'input'`; finish the deploy and it resumes.

## [0.150.0] — 2027-01-01

### Added

- **A routine policy can know who pressed run now.** `can_run` gets no request, so a project could not tell a person's run
  now from a scheduled firing. A policy may now have a `before_run_now(request, routine, thread_id)`, called for
  `POST routines/<id>/run/` only, with the thread id that the `202` then carries. It runs after every other check and before
  the enqueue, in the same transaction, so what it writes is rolled back when the firing cannot be enqueued. It refuses by
  raising `RoutineFiringRefusedError`, a `409` with its text. An `async def` is refused at construction. A policy without the
  method needs no change. See
  [Know who pressed run now](https://artui.github.io/django-ag-ui/routines/#know-who-pressed-run-now).

### Fixed

- **A widget refresh that crashed no longer makes the next one a `429`.** An unexpected error, such as one your `deps_factory`
  raised, used up the person's refresh, so the widget could not be read again until the interval ended. Now the
  next refresh passes at once, also after a crash while the browser's results were being put in, and after one in the agent's
  `read_widget`. The error is raised as before. A tool that fails, a request that is cancelled and a worker that is
  killed still cost the interval. While workers of this release and an earlier one run side by side, each release
  counts its own interval, so a person may refresh a widget once on each. See
  [What each viewer sees](https://artui.github.io/django-ag-ui/widgets/#what-each-viewer-sees).

## [0.149.0] — 2027-01-01

### Added

- **Someone who may not change a shared widget is told that they can have their own version.** They could always save a new
  drawing of the chat as a widget of their own, but the agent did not know, and only said that it could not change the widget. Now
  `read_widget` adds `mayChange: false` and `maySaveOwn` for a person whom `can_write` refuses, and its description tells the
  agent to draw the widget they want from the data tools and to say that they can save it. An `update_widget` call refused
  for the same reason says so too. Where `can_write` raises anything but `PermissionDenied` while these are asked, the keys
  or the sentence are left out and the call still answers. For `maySaveOwn` the policy's `can_write` is asked about a new
  widget that has no content yet, as it already is for the list's `modes`. See
  [Their own version](https://artui.github.io/django-ag-ui/widgets/#their-own-version-of-a-widget-they-may-not-change).
- **The page hears of a widget the chat updated.** An `update_widget` that was approved and written sends one `ag_ui.invalidate`
  with the keys `widgets` and `widgets/<id>` and the reason `widget_updated`, and one that wrote nothing sends none. The
  person's next refresh of that widget then passes at once, where an earlier refresh made it a `429`; with the cache down
  the update still answers and the page still hears of it. `WIDGETS_KEY` is
  exported. **Check a page that treats any non-empty `invalidated` list as "refetch only these"**: it gets one after
  an update now, so it no longer refetches everything for that run. The web component's own clock can still hold a
  refresh back. See [Telling the page](https://artui.github.io/django-ag-ui/widgets/#telling-the-page).
- **A system check, `django_ag_ui.W003`, warns of an `AGUIServer` on a `DjangoSessionConversationStore`**, also under a
  `ScopedConversationStore`. Such a mount keeps no thread: a run saves while its response streams, after Django has saved
  the session, so `threads/` does not list it and `threads/<id>/` answers 404. The store is unchanged and no mount is
  refused, but **`manage.py check --fail-level WARNING` fails on such a mount** until the store is changed, for example
  to `DefaultConversationStore`, or `django_ag_ui.W003` is silenced in `SILENCED_SYSTEM_CHECKS`. A subclass of
  `AGUIServer` is warned of too; `AnswersServer` keeps its own `django_ag_ui.W002`. The examples on the configuration
  page use `DefaultConversationStore`.

### Fixed

- **A connector its policy gives an `unavailable_reason` for is no longer listed by a save.** A `PUT connectors/<id>/`
  that adds an always-allow, or where a tool carries `viewUri` (`null` included) or `"appOnly": true`, listed the
  server's tools as usual. It now answers `409` with the reason (unless a check on its body refuses it first), sends the
  server nothing and saves nothing. That covers a save which only takes tools away or renames and still carries either
  key. One without them is saved as before. See
  [A connector that may not be used](https://artui.github.io/django-ag-ui/connectors/#a-connector-that-may-not-be-used).
- **A run whose body sends `tools` or `context` as `null`, or leaves either out, now runs.** AG-UI 1.0 allows
  both, and the endpoint raised `TypeError` on them. A queued start sent that way runs in its worker too.
  `messages: null` is still refused. `DjangoAGUIView.serve` takes a `RunAgentInput` with either as `None` too.

## [0.148.0] — 2027-01-01

### Changed

- **The floor is now django-spec-agents 0.79.0**, where it was 0.77.0. **Run `migrate`, then replace the workers, then the
  other processes.** Two migrations add columns and indexes to the step store's tables. On PostgreSQL they block
  writes to those tables while they run, and the first blocks reads too. See
  [Upgrading to 0.78](https://artui.github.io/django-spec-agents/storage/#upgrading-to-078). What else changes here:
  - If you come from django-spec-agents 0.76 or older, follow
    [Upgrading to 0.77](https://artui.github.io/django-spec-agents/storage/#upgrading-to-077) too. After `migrate`, an
    approval sent to a process still on the old release fails with an `IntegrityError`. Its call does not run, and the
    person can approve again.
  - **Turn on `WorkQueue(enforce_budget=True)` once every process, web processes included, runs this release.** It is off by
    default. A worker on django-spec-agents 0.77 refuses a start that has a budget, and the run never begins. Any process on
    0.77 does not count its runs, and can save a thread without its budget, so its later runs have none.
  - Code of yours that writes to `DefaultStepStore` itself: a snapshot or an event you read now carries its
    `idempotency_key`, so set it to `None` on a copy you change and save again, or the store drops it as a repeat. And
    `register_run` raises `ValueError` for a record whose `registration_id` is not the stored run's.
  - A connector whose server dies before or during a call no longer ends the run: the model is told that the call failed.
  - `LoggingAuditLogger` prints only the error's class names for a connector's failed call, where it printed the message. An
    alert that matches the message has to match the class name.
  - The `[connectors]` extra needs `fastmcp-slim` 4.0.6 or later.
  - The new command `agent_store_prune_runs --older-than 90d` deletes the step records of old threads. Nothing is pruned
    unless you run it.

### Fixed

- **A queued start of a child session is taken by a worker that still runs the release before.** With django-spec-agents
  0.78 or later, each such start named a `budget`, also where none was set, and a worker on 0.77 refused it, so the run
  never began. Now the start names a budget only if it has one. This covers every queued start of a thread with a stored
  lineage, such as a routine's that acts as an agent.

### Documentation

- **The detached runs page says what a replay of a deleted thread answers**: one `RUN_ERROR` on the stream, and no events on
  the JSON page. See [Once the run has ended](https://artui.github.io/django-ag-ui/detached-runs/#once-the-run-has-ended).

## [0.147.0] — 2026-12-31

### Added

- **A system check warns of an `AnswersServer` whose store never keeps an answer.** On a
  `DjangoSessionConversationStore` every POST started a new paid run and the GET after it answered 404, because Django saves the
  session before the run ends. Only `detach=True` and a shared skill refused that store; any other mount
  took it in silence. Now `manage.py check` reports it as `django_ag_ui.W002`, also under a
  `ScopedConversationStore`, and names a store to use instead. No mount is refused, but
  `manage.py check --fail-level WARNING` fails on it until the store is changed or the warning is silenced with
  `SILENCED_SYSTEM_CHECKS`. See
  [Which stores keep an answer](https://artui.github.io/django-ag-ui/answers/#which-stores-keep-an-answer).

## [0.146.0] — 2026-12-31

### Fixed

- **The prompt of a run that was killed before its first reply is no longer lost.** With a `step_store=`, such a run left
  nothing to resume: a resume of it was a `404`, the client went on from the run before, and the prompt was gone from the
  stored thread, as was what an edit or another branch had changed with it. Now a run stores its history and its
  thread as it sends its first request, and a resume goes on from there. This holds with and without a `run_store=`, and for
  the first run of a thread. A run that failed before any reply on the thread's first prompt can be resumed too.

  A run writes one more step snapshot than before, with the history of that request. While a run waits for its first
  reply, `threads/<id>/` already lists its prompt. In `runs/`, a run that waits for its first reply, or failed before it,
  now reads `continuable: true` with its prompt as `preview`. It needs no migration. See
  [Which run a resume continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).

- **A question can be answered after the server was killed as it asked it.** The person sees a question or an approval just
  before the server records that the thread waits. If the server was killed in between, on a mount with a
  `run_store=` and for a signed-in user, a resume with the answer was a `404`. Where the run had finished a step before it
  asked, the answer was dropped with a warning or the resume ended in `RUN_ERROR`. Now the answer, the approval or the denial is taken and
  the run goes on, as it did without a `run_store=`. An approval still runs its call once, and never after a denial
  the model has begun to reply to.

  The killed run holds its thread for up to 30 seconds. An answer sent in that time gets a `409` that names the run, where it
  could be a `404`: send it again after that. It needs no migration. See
  [A question whose run was killed](https://artui.github.io/django-ag-ui/tool-approval/#a-question-whose-run-was-killed).

## [0.145.0] — 2026-12-31

### Added

- **A page can store the results of its tools, and that it met its limit of rounds, without starting a run.** The results of
  the last round were never posted, since no run followed. After a reload from the server's history the agent was told
  that the call did not finish, and could run it again. And a run that met the limit was stored like one that the person
  stopped, so another tab or device could not offer to continue. Now `PATCH threads/<id>/` also takes
  `{"stopped": {"run_id", "reason": "round-limit", "limit"}, "results": [...]}`, and `GET threads/<id>/` gives the results
  among its messages, with `stopped` beside them until the next run starts. Only results for calls that the thread's last run left
  open are taken, and only from the thread's owner. A resume of that run, and a replay of it, have the results too. It needs
  no migration. The page has to send it, so with a page that does not, nothing changes. See
  [A run that met the page's limit](https://artui.github.io/django-ag-ui/concepts/#a-run-that-met-the-pages-limit).

  The server's own record in a stored thread can hold three new keys, `waits`, `left` and `stopped`. Code of yours that keeps the
  record as it is has nothing to do.

### Changed

- **The floor is now django-spec-agents 0.77.0**, where it was 0.74.0. **Run `migrate`, then replace the old processes.**
  An approval sent to a process still on django-spec-agents 0.76 fails without running its call, and can be sent again. See
  [Upgrading to 0.77](https://artui.github.io/django-spec-agents/storage/#upgrading-to-077). What else changes here:
  - Deleting a thread in `DefaultConversationStore` also deletes its runs' logs and step snapshots, so none of them is
    served after it. A live run keeps its own. See [What a run's log
    keeps](https://artui.github.io/django-ag-ui/detached-runs/#what-a-runs-log-keeps).
    An answer to a call such a thread parked is then a `404`, also where the approval had been given back, which was a
    `409`.
  - Code of yours that reads a snapshot from the step store, changes it and saves it again sets `idempotency_key=None` on
    the copy from django-spec-agents 0.78.0, or the store drops it as a repeat.
  - When `headless_throttle=` refuses the work of a named agent, the thread that asked for it is now sent one report that
    it failed. It was told nothing.
  - An always-allow from before django-spec-agents recorded that a tool only reads asks again, unless the tool says that
    it only reads.

### Fixed

- **The runs list no longer gets slower with every run a person has made.** Over `DefaultStepStore`, or any step store with
  its `list_newest_runs`, `runs/` reads only the runs that `RUN_LIST_LIMIT` keeps, in two queries. It read all of the
  person's runs, and then asked for a snapshot once per run it kept. A `RUN_LIST_LIMIT` of `0`, and a store without the
  method, are read as before. `ScopedStepStore` forwards the method where the store it wraps has it.
- **Nor does the list of a routine's firings.** Over such a store it reads the runs of the threads it lists, with one query
  for each, where it read all of the person's runs in one. A long list on a short history takes more queries than before,
  at most `THREAD_LIST_LIMIT` and one more.

## [0.144.0] — 2026-12-31

### Changed — BREAKING

- **Delete the run logs from before 0.131.0 when you upgrade.** This is for every project with a `run_store=`. Run

  ```bash
  python manage.py agent_store_prune_run_logs --older-than 24h
  ```

  and keep it on a schedule, since nothing else deletes a log. It leaves the logs of a thread that waits on an answer, which
  is whole once it is answered, and a later run of the command deletes them. It covers `DefaultRunStore` only: a run store
  of your own needs its own pruning. This package deletes nothing itself. See
  [Upgrading to 0.144.0](https://artui.github.io/django-ag-ui/detached-runs/#upgrading-to-01440).

  A log from before 0.131.0 does not hold the thread its run began on, and a resume no longer works that out from the logs
  of the runs before it. So a resume from such a log can lose parts of earlier turns, or bring back parts that were
  replaced, mostly where runs of the thread were killed or failed. Once compacted, an edit of a prompt from such a run can
  also be refused with "was compacted out of the history", and the stored thread stays as it was. That is
  normally permanent for that message. Logs deleted before the killed run is resumed often avoid the refusal; deleted
  later, they seldom do. Deleting them does not bring turns back: a killed run that is resumed without its log can lose its
  own prompt too. If you upgrade from before 0.131.0 directly, the logs of the last day are
  left until a later run of the command. The cases are listed under
  [What is still lost](https://artui.github.io/django-ag-ui/stored-threads/#what-is-still-lost).

### Removed

- **The search through the logs of earlier runs for the thread that a killed run began on.** Each log since 0.131.0 holds a
  copy of that thread, and a resume reads only that. Two rare losses are new for these logs too, and are now known limits:
  - Where the run store refused the copy, which it reports as an error, a resume can lose or bring back the same parts as
    with an old log. Where the start of the run was not saved either, the same edit can be refused.
  - Where the copy lacks a file and the stored thread does not hold it either, the file is left out and the rest of the copy
    is used. This is a picture the model made, or any file a client sent to a queued run, such as a picture, a document,
    audio or video. A prompt that was only that file goes whole.

## [0.143.0] — 2026-12-31

### Added

- **The answer of `update_widget` lists more of what is not live after an update.** `noLongerBound` has the paths the old
  widget refreshed and the new one does not, such as a value moved to a path that was already frozen or written as text.
  `newlyUnbound` has the new actions that no tool is bound to, such as that of a button redrawn under a new component id.
  Each is there only when it has something to list.

### Changed

- **A new prompt posted alone to a stored thread, by a run that resumes nothing, is now added to the thread.** The earlier
  turns stay, then come the prompt and its answer. Until now such a run began the thread anew, and every earlier turn was
  gone once it ended. The client's next posts, which hold only the turns since that prompt, keep the earlier ones too. The
  model still reads only what was posted. A client that relied on this to start afresh has to use a new thread id. A post of
  the whole thread replaces it as before, and so does a stored prompt that is sent again alone.

### Fixed

- **`update_widget` refuses to rename the action of a button that worked where no tool could be bound to the new name.**
  The widget was replaced, the button did nothing, and the agent was not told. A component that keeps its id counts as the
  same button. Where the model failed, the answer says to try again.
- **The model no longer reads a prompt or an answer that a host deleted or reworded in a stored thread.** A resumed run
  still sent the old text, until a compaction dropped it. It now sends what the host left. Where a summary may tell of the
  old text, the model reads the stored thread in its place, in full, and the run may compact it again. A tool call and its
  result stay in what the model reads, and a prompt that a host added is still not sent. The thread's record holds about
  56 bytes more for each message. A change made before the first run on this release is not seen.
- **A deleted or reworded message stays so when a run before the last one is resumed**, as after a run that failed. With
  a run store, its old text came back into the thread.
- **A turn is no longer stored twice where a host took out a prompt of it, its notes and the thread's record.** The next
  resume added the turn again, with the ids of its tool calls repeated.

## [0.142.0] — 2026-12-30

### Changed

- **A prompt that a compaction dropped can be edited or asked again on a resumed run.** It ended in `RUN_ERROR`. The
  model now reads the turns before it from the stored thread, in full, and the run may compact them again. A run
  recorded before 0.134.0, or in a thread where two prompts share an id, is still refused, and the error says "was
  compacted out of" only where there was a compaction.
- **A run that is sent the thread's first prompt again and fails before any reply leaves nothing to resume** also where
  the prompt was one of several, or is edited and sent with others. A resume of that run is a `404`. It already was where
  the thread's first turn held that prompt alone and it was sent alone.
- **An approval posted with the first of several prompts that led to its call is a `400`**, as it already was with the
  last of them: a prompt sent again takes back the call.

### Fixed

- **The model no longer reads what an edit or a resend cut.** Where the prompt was one of several sent in one turn, its run
  had failed before any reply, or it was posted ahead of a new one, the model still read the old text and what followed
  it, ahead of the new text, on that run and on every resume after it. A summary could tell it of them too. Without a
  conversation store, it can still read them after a compaction, and keeps the summary of the turns before the prompt.
- **A run that fails after a tool call and a compaction still records the thread's prompts**, so that they can be sent
  again. A resume of it was refused.
- **A file sent with an edited prompt stays** in more threads whose run was killed and whose start was not saved: a
  compaction could remove the prompt before the run took a snapshot.

## [0.141.0] — 2026-12-30

### Added

- **An answer can finish and be stored after its reader leaves. Opt in with `AnswersServer(detach=True)`.** It holds for
  a first run and a regenerate, per-principal and shared. The mount then needs `RUN_TIMEOUT_SECONDS` and is refused at
  construction without it, or with a conversation store that keeps no answer past its request, such as the session one.
  Unset, a reader who leaves still cancels the run. See [Detached
  answers](https://artui.github.io/django-ag-ui/answers/#detached-answers).
- **`POST answers/<skill>/cancel/` cancels an answer's run, on a mount with `detach=True`**, since closing the request
  no longer does. A run that completes before it sees the cancel, within about ten seconds, still stores its answer. The
  body is `{"subject": "<id>"}`, the `subject` check is the GET's, and it answers `202`, or `404` with no run in
  progress. A person may always cancel their own answer. A shared answer's run is cancelled only by a reader whom the
  skill's `can_regenerate` admits: a shared skill without one answers `403` to everyone, the reader who started the run
  included.

### Fixed

- **An answer's GET says `done`, with its date and its degraded mark, as soon as its run has stored it.** It said
  `running` until the run was recorded as ended, so a GET sent when a followed response closed had no answer and no date.
  A plain POST in that moment returns the stored answer too, where it was a `409`; a regenerate is still a `409`.
- **A stored answer stays when its run fails after storing it**, as when the write of its last event is lost or the
  process dies there. It was a `404`, and the next POST paid for it again. Answers stored by an earlier release keep the
  old rule.

## [0.140.0] — 2026-12-30

### Added

- **A saved widget's `version` is in its fetch, in each refresh and in what `read_widget` tells the agent**, so an open
  page or an agent can notice that the widget's content was replaced after it was read. Sharing a widget leaves it as it
  is. A list row and the answer to a save do not have it. See [Which version an answer is
  of](https://artui.github.io/django-ag-ui/widgets/#which-version-an-answer-is-of).
- **A connector policy can say why a connector cannot be used. Opt in: add `unavailable_reason(request, connector)`
  to your `ConnectorPolicy`.** Both connector lists carry the text as `unavailableReason`, and Test, Connect and
  turning the connector on answer `409` with it; removing it and signing out still work. A run leaves the connector
  out, a reason given during a run refuses the next call, and its views answer
  `This connector cannot be used right now.` without the text. A policy without the method behaves as before. See
  [A connector that may not be used](https://artui.github.io/django-ag-ui/connectors/#a-connector-that-may-not-be-used).
- **A [Recipes](https://artui.github.io/django-ag-ui/recipes/) page**: tools for one group of people, telling a
  browser's run from one the server started, hearing that a run ended, and testing your mounted server without a model.
  Each recipe says what it does not cover: `tools/` lists nothing that a `toolsets=` function returns, a person's
  queued run looks headless on the worker, and no hook runs when the process dies. Nothing changes in the package.
- **In the chat about a saved widget, the agent can replace it, once the person approves.** A new tool,
  `update_widget`, puts the latest drawing in the widget's own row, so its id, pins, owner and scope stay and nobody
  saves, shares and pins a second one. The card says that the update is final, and for a shared widget that everyone
  gets the new one. It is offered with nothing to switch on, wherever `read_widget` is and the policy's `can_write`
  admits the person, and never in a routine or another run nobody is watching. A tool of yours called `update_widget`
  keeps the name when it is in the registry, the MCP server, the specs or a plain function toolset. **Rename one held by
  a wrapped toolset, a function that returns a toolset or a capability**, or a chat about a widget ends with an error. **`saved_by` becomes the person who approved**: where your `can_write` goes by it, a shared widget a
  colleague updated is theirs once it is taken back, which the card says. **A `widget_toolset` you pass to
  `DjangoAGUIView` yourself** now takes four arguments and returns a `FunctionToolset`. See [Updating from the
  chat](https://artui.github.io/django-ag-ui/widgets/#updating-from-the-chat).
- **`AGUIServer(before_run=...)` lets you refuse a chat run with your own answer**, such as a `402` for a plan with no
  runs left. It is a plain `def` that gets the request, the thread id and the run id, and returns a response to refuse
  or `None` to go on. It is asked about a start, a resume, a fork and a detached start for a queue, after the other
  checks and before the thread is claimed, so a refused resume leaves its call to be answered and a refused fork leaves
  no copy. `throttle=` still runs before it and is spent either way. An `AnswersServer` keeps its own `before_run=`,
  whose type is `BeforeRun`; this one's is `BeforeChatRun`. See
  [`before_run=`](https://artui.github.io/django-ag-ui/configuration/#before_run).
- **`AGUIServer(headless_throttle=...)` limits the runs nobody posted**: child sessions, wakes, routine firings and
  your own headless starts, which `throttle=` never saw. It takes the same `Throttle`, counts a run once, also with a
  queue, and raises the new `HeadlessThrottledError`, with `retry_after`, before the thread is claimed. The
  child-session tool tells the model when to try again. **A refused wake is logged and leaves its message queued, and
  nothing retries it by itself.** See [When the limit is
  spent](https://artui.github.io/django-ag-ui/detached-runs/#when-the-limit-is-spent). Without either argument
  nothing changes.
- **An approval card for a routine can name the day: Monday, where it showed `0`.** With `routine_authoring=True`,
  `tools/` now lists `list_routines`, `create_routine`, `update_routine` and `pause_routine`, with the weekdays' names in
  the language of the request. agents-web-components reads them from there, and View raw still shows the numbers.
  There is nothing to switch on, and without `routine_authoring` the route answers as before. A `ToolsView` you build
  yourself lists them when you pass it the new, optional `routine_toolset=`. See [Let the agent write
  routines](https://artui.github.io/django-ag-ui/routines/#let-the-agent-write-routines).

## [0.139.0] — 2026-12-30

### Added

- **`routines/<id>/runs/` says how the newest firing ended. Opt in: add an `outcome` method to your firing queue.**
  Its entry then has `outcome` beside `state`: `completed`, `error`, `cancelled`, `timed_out`, or `waiting` while its
  thread still waits on a person. Until now a firing that failed read `finished`, like one that worked. Copy the
  method from [Queuing a headless
  run](https://artui.github.io/django-spec-agents/spec-tools/background-runs/#queuing-a-headless-run). A queue without
  it gets the answer it got before, and a model that keeps the default `thread_waits` never sends `waiting`. See
  [Run now and recent runs](https://artui.github.io/django-ag-ui/routines/#run-now-and-recent-runs).
- **The routines editor's `400` says which field broke which rule.** Beside `error` it has `field`, the key of the
  write at fault, `code`, such as `name_too_long`, and `params`, such as `{"limit": 120}`, so a page can word the
  refusal itself. A key is absent where the refusal has no such part, and an `InvalidRoutineError` your own policy
  raises without them answers `error` alone, as before. See
  [Errors](https://artui.github.io/django-ag-ui/routines/#errors).
- **Always allow on a connector's tool records whether the server says the tool only reads**, so a run asks again once
  the server stops saying so. Saving the tools screen records it for each tool, and ticking *Always allow* on an
  approval card records it for that tool, also where the approval is older than this record. Any other save keeps what
  was recorded. **That tick now calls the connector's server**, once, before it saves: when the server cannot be
  reached, asks for a sign-in or lists the tool otherwise than approved, the save answers `502`, `409` or `422` and
  stores nothing. A client of your own that sends `alwaysAllowed` without `viewUri` gets the same answers. The
  editor's Test answers `alwaysAllowed: false` for a tool whose always-allow has ended. **To renew one from an approval
  card, the save has to mark that tool with `"newAlwaysAllow": true`**, which renews no other. agents-web-components
  0.82.0 and older does not send it, so there the tool goes on asking until it is saved from the tools screen, where
  any save renews. A save is a `409` when another one changed the connector's tools after it began. See
  [Connectors](https://artui.github.io/django-ag-ui/connectors/#the-editor).
- **A thread parked on a connector's call now names the connector in the thread list.** Its interrupt
  carries `metadata.connector` with the keys and values the live stream's had when the run stopped, so
  an approval card drawn after a reload, or on a routine's thread, says whose server is asking and can
  offer "Always allow". `canAlwaysAllow` is left out where unknown, and no other call has the key. A
  thread parked by an earlier release lists none. **Deploy order:** every process that reads the run
  store runs django-spec-agents 0.71.0 or newer before any of them runs this release, and a rollback
  below 0.71.0 fails while a thread is parked with a connector. **A `RunStore` of your own** has
  to load `connector` back as django-spec-agents' `WaitingConnector`: with a plain dict the thread list fails.
- **The audit records this package writes name their user.** `user_id` is now set on the `agent.run` record of a
  run that was cut off or failed, on `answers.shared_run`, and on the `mcp_apps.*` record of a view's request, which
  also has `clearance="approved"` for a `tools/call`. A connector's tool called from a view names the person on its
  own record too. `None` stands for an anonymous user. A shared answer's run acts as the shared identity, so its
  `user_id` is the `shared_user=` account or `None`, and who asked stays in `reader`. Nothing to set. See
  [Whom a record names](https://artui.github.io/django-ag-ui/concepts/#whom-a-record-names).

### Changed

- **Requires django-spec-agents 0.74.0 or newer** (was 0.70.0). Read its
  [changelog](https://github.com/Artui/django-spec-agents/blob/main/CHANGELOG.md) from 0.71.0; what you notice through this
  package:
    - **An approval of a call whose conversation was deleted is now a `404`**, and the call does not run. With `DefaultConversationStore` and `DefaultRunStore` it was a `409` on a mount with
      `inbound_queue=`, and **on a mount without one the call still ran**. The `409` stays where the conversation's
      row went without the store's `delete`. See
      [Child sessions](https://artui.github.io/django-ag-ui/detached-runs/#child-sessions).
    - **A connector call that its server refuses is drawn as failed**, where it was retried, and it no longer counts
      against the tool's retries. An audit query that matches `ToolRetryError:` has to match `ToolFailedError:`.
    - **Turning a connector off, signing out of it or taking back an always-allow stops the next call** of a run
      already going.
    - **A deleted conversation's files go when the outermost transaction commits.** A test inside Django's `TestCase`
      sees them go only under `captureOnCommitCallbacks(execute=True)`.
    - **`agent_store_prune_run_logs` keeps the logs of a waiting thread**, so an approval that waited longer than the
      window can still be answered. A thread nobody answers keeps its logs until its conversation is deleted.
    - **`LoggingAuditLogger` lines have `user=` and `clearance=` before `answered_by=`.** Check any code that parses
      them.
- **A connector your policy hides from the caller now stops the next call of a run already going.** A run asks
  the policy's `visible` again before each connector call, where it read it once, so a `visible` that queries
  makes those queries per call. Building a run still reads it once. A policy with a `recheck_call` method is asked
  that before each call, in place of `visible`, `can_write` and `can_always_allow`. See
  [In a run](https://artui.github.io/django-ag-ui/connectors/#in-a-run).

## [0.138.0] — 2026-12-30

### Security

- **An `AnswersServer` no longer replays an answer to a person who lost access to its subject.** Its
  `threads/<id>/events/` route checked who owns the answer and never the skill's `subject`, so after
  `subject` began to return `None` it still sent that person the answer, the prompt and the results of the
  tool calls. The route is now off by default. Other users never got the answer, and shared answers were
  never served there. **This breaks a client that calls the route directly, and an
  `agents-web-components` element older than 0.21.0**: use `answers/<skill>/events/?subject=<id>`, which
  runs `subject` on every request. `AnswersServer(thread_events=True)` mounts the route again, with the
  owner as its only check. Without it, the mount's entry in an `AgentsDirectory` declares
  `transport.resumable` false; see [The routes](https://artui.github.io/django-ag-ui/answers/#the-routes).
- **A chat mount no longer replays an answer either.** An `AGUIServer` that shares its `run_store=` with an
  `AnswersServer` sent the same person the same answer from its own `threads/<id>/events/`, also after `subject`
  refused them. It now answers the `404` of a thread with no run for a thread id with the whole form of an answer's:
  `ans-` and 40 characters from `0-9a-f`. Any other thread of yours whose name begins with `ans-` is served as before.
  **This breaks a client that follows an answer through the chat mount**: use
  `answers/<skill>/events/?subject=<id>` on the answers mount. **One case stays open**: a chat mount whose
  `conversation_store=` is the answers mount's store with no scope of its own still lists and opens the person's own
  answers in `threads/`, whatever `subject` says. Give it a scope too, which hides the threads it stored without one;
  see [Answers](https://artui.github.io/django-ag-ui/answers/).

### Changed

- **With a `run_store=` and a `step_store=`, an answer to a held call is claimed in the step store too**, as it is on a
  mount with only a `step_store=`. Each such answer writes a claim there. After a worker is killed, the approval first
  gets the `409` that names the dead run, while that run's hold on the thread lasts (up to 30 seconds), and then the
  `404` until the claim lapses, `RUN_TIMEOUT_SECONDS` after the answer or 30 seconds with no such limit. After the
  upgrade, a denial that 0.137.0 was still answering can be approved, where a hard kill stopped its process during the
  model's reply to it, on a mount with a run store.
- **With a `run_store=`, resuming a run with an answer to a call that already ran answers `404`** and names the call
  in `calls`, as on a mount without one. It ended in `RUN_ERROR` and left the thread failed.

### Fixed

- **With a `run_store=`, a run that ends before an approved call started gives its approval back.** When a run was
  stopped during the first of two approved calls, or stopped, timed out or failed before any call started, no request
  could approve what was left, and the person had to ask the model again. Post the whole thread with the approval
  that is left, or, where no call had started, resume the run that asked. A call that started stays used up. This takes
  a `step_store=` that [hands an approval to one
  run](https://artui.github.io/django-ag-ui/tool-approval/#one-approval-runs-a-call-once), as `DefaultStepStore` does;
  with only a `run_store=` such an approval is still used up.
- **A resume that answers a held call and sends the prompt that led to it again is refused** with a `400` that names
  the call in `calls`, with and without a `run_store=`. It ended in `RUN_ERROR`, stored the prompt without an answer, and with a
  `run_store=` left the call with no way to approve it. The call now stays held. Send the answer alone, or post the
  whole thread with the edited prompt, the call and the answer, which takes both.
- **Without a run's log, a message a tool enqueued is stored once after a later prompt was sent again.** That is with only a
  `step_store=`, for an anonymous caller, or once the log is pruned, and with a compaction that keeps user messages, such
  as `SummarizingCompaction(keep_user_messages=True)`. Where the prompt after the message's turn was sent again, and a
  resume then went on from the run that had answered it first, 0.137.0 stored the message a second time under the same id, or
  dropped the call, the result and the answer of its turn. A thread already stored so is not changed.
- **Without a run's log, a thread keeps its earlier turns after a prompt was sent again twice.** On the same mounts, once a
  compaction had shortened the history, the second of those runs could start without the compaction's summary. In 0.137.0 a
  resume from it, made after another branch was stored, then dropped whole turns before that prompt. A thread already stored
  without them is not changed.
- **A tool's view stays in the thread where a client shows the answers in another order than the server stored them.**
  The next post dropped the view, and those after it, from the stored thread, so from a reload and a rejoin. It
  happened where one of several parallel tools sent a message of its own or they finished out of order, and where a
  resumed run called a tool under a call id the thread already had. What the model reads does not change. A picture
  the model made after such answers is still dropped.
- **A thread that holds a message without an `id` takes the next message again.** Where a host's own code had stored
  one, each post, each headless run and reading the thread through `threads/<id>/` failed with an error, and a resume
  dropped the message from the thread. The run now names it as a replay
  does, after the thread and its place, and marks it with
  [`named_by_server`](https://artui.github.io/django-ag-ui/configuration/#what-the-server-records-in-a-stored-thread)
  in its `metadata`. It stays in its place, also where a client that does not know it posts the whole thread.

## [0.137.0] — 2026-12-30

### Added

- **A stored thread names the run that last saved it.** Each save adds one `activity` message of the
  type `ag_ui.saved_run` to the stored messages, `{"run": <run id>, "last": <id of the last message>}`,
  in the same store call. The save at a run's start adds `began` and `asked` to it. A resume reads it to tell
  whether the thread already holds the steps of the resumed run. The `threads/` routes, a replay, the run log and
  the model never get it, and one a client posts is dropped. Code of yours that reads `Conversation.messages` from
  the store sees one more message, ahead of the last one, and should leave it there when it saves the thread; see
  [`conversation_store=`](docs/configuration.md#what-the-server-records-in-a-stored-thread). After a
  rollback, an older release sends it to clients, and the web component draws nothing for it.

### Changed

- **With a `step_store=`, the thread is saved at a run's first step, with its new turn, and again as it ends.** A
  `ConversationStore` gets one more `save` for each run, so code of yours that counts saves or acts on each one sees
  two. The turns that an edit or another branch replaces leave the stored thread at that step, also where the run is
  then killed. A run that is killed before it leaves the thread as it was. A run that resumes nothing, and whose
  post holds neither the first message of the stored thread nor an answer of it, is saved only as it ends.
- **After a compaction, a resume drops the turns that only another branch holds**, a prompt that got no answer
  included, as it does without one. This reverses the exception 0.134.0 documented for a compacted history, and
  it is so for runs that were saved as well as for killed ones. Resuming a run of the other branch brings its
  turns back.
- **After a compaction, the old answer of an edited prompt goes**, for saved runs too. Where the client had
  posted the whole thread to the run after the edit, a resume could store the old text and its answer. A replaced
  picture counts as an edit.
- **A killed run that was posted only a prompt, and resumed nothing, begins the thread anew.** Where a client
  posts an edited or a new prompt alone, without the turns before it and without naming the run it resumes,
  those turns leave the thread, as they do when that run is saved. They stayed where a compaction had removed the
  prompt from the run's history. To keep them, a client resumes the run before, or posts the whole thread.
- **A prompt edited to only a picture that no store holds leaves the thread**, with its old text and answer. The
  answer to the picture stays. That is so where the picture was sent as bytes, another branch was saved over the
  thread, and a compaction had removed the prompt before the run took a snapshot.

  See [Which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).
- **The thoughts of a failed run leave the stored thread with the next run** where that run was saved and a
  compaction had removed its turn from the history. They stayed before. The thoughts of a killed run still stay.
- **An MCP Apps view's failed call is audited without the exception's text.** `error` on the
  `mcp_apps.tools/call` and `mcp_apps.resources/read` records held `repr()` of the exception for
  a failure with no code of its own and for a connector's credential that could not be read,
  whether the server was a connector or one of your own toolsets. It now holds the class names of
  the exception, its causes and a group's members, and the file and line it was raised at:
  `-32603: RuntimeError, ValueError (raised at /srv/app/tools.py:41)`. An audit logger that
  matched on the message needs the class name instead. What the browser is sent is unchanged.

### Fixed

- **A resume goes on from the stored thread**, and no longer works it out from the history the model reads. A
  compaction shortens that history, so a resume after one could lose turns, repeat them or bring old ones back. This
  needs nothing from a host, and it lifts the limits that 0.134.0 listed for the stored thread. A thread already
  stored without something is not changed.
- **A run killed before its save is stored as if it had saved itself** once it is resumed, with its steps read from its
  log. That takes a `run_store=` and a signed-in user. It keeps what it lost: calls and results that a compaction
  removed, the turns and steps of killed runs before it, the result of a question it was sent, the new text of an
  edited prompt, a message a tool enqueued, an answer that was cut off partway, and the ids its messages streamed under.
- **What your code changed in a stored thread stays**, a prompt or an answer that it added, reworded or took out. A
  later run stored a prompt again that had been taken out, dropped one that was added, or put the old wording back.
  The model still reads such a message as it was until a compaction removes it from the history.
- **Pictures and notes stay when a client posts its whole thread after your code added or deleted a prompt.** They
  were placed only up to the first message that differed, and every later one was dropped.
- **A run that fails or is cancelled keeps the message its tool enqueued.** The run was saved without it, and
  a later compaction could lose it for good. It is now stored with the run, once, as the activity it streamed as and where it
  streamed. A file enqueued as bytes is left out, as when a run completes. This is so on every mount and needs nothing from a
  host. A thread saved without such a message is not changed.
- **A prompt keeps its `metadata` where a compaction removed it** from the history of a run that the thread does
  not hold. That is so for a run logged by an earlier release too.
- **A connector failure no longer logs a URL that holds a key.** A failed `callback/`, a
  credential that could not be read or refreshed for the list, the editor or its test, and
  a `view_connect_domains` or `can_always_allow` that raises in a run each logged the whole
  exception with its traceback. Each `ERROR` on `django_ag_ui.connectors` now names the
  connector, the class names and where the exception was raised, with no message and no
  traceback. `docs/connectors.md` lists the lines. The second record a view's tool call gets,
  and the warning for a connector that leaves a run, come from `django-spec-agents` and can
  still hold the message.

## [0.136.0] — 2026-12-29

### Added

- **The connector callback page also posts its message on a `BroadcastChannel`** named
  `ag_ui.connector_authorized`, the message's `type`. It reaches every open page of the callback's
  own origin, also where the browser cut the popup from the page that opened it, which Django's
  default `Cross-Origin-Opener-Policy` does. The message to the opener is unchanged, so a client
  that listens to both can get it twice. `docs/connectors.md` now also says what a page on another
  origin than the API has to set.

### Fixed

- **`authorize/` and `callback/` answer `Cross-Origin-Opener-Policy: unsafe-none`.** Django's
  `SecurityMiddleware` gave them `same-origin`, so the message to the opener never arrived, whatever
  the page itself sent.
- **The connectors editor's test no longer calls a server for a member who never signed in to it.**
  On a connector that is not shared, with no credential stored for the caller, the test is `409`
  with `"status": "needs_sign_in"`, and so is a `PUT` that approves views. A shared connector with no
  credential is tested as before.
- **A server the test cannot list is logged.** The `django_ag_ui.connectors` logger gets an error
  with the connector's id, the class names of what was raised and, when the server answered the failed
  call with an error, its HTTP status, so a `401` and a `500` read apart, except for a server that
  refuses the older SSE transport's stream, which logs no status. It has no message or
  traceback, since either can quote a URL that holds a key. The `502` answer is unchanged.
- **A view of a connector you can no longer use says so**: "This connector is not available to you
  now." The MCP Apps route answered `The agent has no server 'connector-7'`. A connector that was
  turned off, taken away or never existed gets the same answer, as does a mount without
  `views=True`, so nobody can probe for other people's connectors. The code is still `-32602`, the
  audit record is unchanged, and a server of your own that is unknown is still named.

## [0.135.0] — 2026-12-28

### Changed

- **The `django-spec-agents` floor is 0.70.0**, in the core dependency and in every extra that names
  it. That release lets a run give back an approval it settled when the approved call never started.
- **The documented `#` conversations source takes several words**, joined by `-`: `#plan-q3` finds
  "Q3 budget plan". The mentions page also says that a space ends the search. The composer, the wire
  contract and `MentionSource` are unchanged, so a source of your own splits the query itself.

### Fixed

- **An approval is not used up when its run is stopped while it is being settled.** Where the run was
  stopped, or the database failed, during the write that settles the approval, the call never ran and
  approving it again got a `404`. It can now be approved or denied again. This is for a mount whose
  `step_store=` hands an approval to one run, as `DefaultStepStore` does, also inside a
  `ScopedStepStore`. A step store of your own needs `reopen_approval` for it. A denial stays used up, and so
  does an approval whose call has started, or whose run is stopped or fails during the next write, which records
  that start.
- **A reloaded thread asks for an approval in the call's own words.** A tool that raises
  `ApprovalRequired(metadata={"x-confirm": ...})`, the routine tools among them, showed that text on the live
  interrupt, but the thread list sent the configured prompt or the tool's name as the interrupt's `message`. The
  text is now stored with the waiting run and sent there, unless it is blank or not a string. Runs that are
  already waiting keep the old text until they are answered.

## [0.134.0] — 2026-12-27

### Fixed

- **A resume keeps every prompt of the thread, with its id, its files and its metadata.** After a resume of an
  earlier run had cut a turn from the thread, a resume of that turn could store a prompt without its image, its
  `metadata` or its id: the first of two sent in one turn, one that a capability had added a prompt to, one whose
  run failed before any reply, and one sent after a run that failed past a tool call. Each step snapshot now lists
  the thread's prompts in order, and the stored thread follows that list. The list takes about 210 bytes for a
  prompt with one file, once in every snapshot. A run recorded by an earlier release has none, and is resumed as before.
- **A prompt of a killed run is no longer lost where a later run was sent a stored prompt.** A run that resumed one
  before the thread's last, and was killed, could lose its new prompt once the next run was killed too. So could an
  image posted ahead of another prompt. This lifts that limit of 0.132.0.
- **A resume of an earlier run shows the text and the image that run was sent** where a branch edited both, where the
  prompt was only an image, and where a capability had added a prompt. The thread kept the branch's version before.
- **An answered question or approval keeps its call and its result** where a branch that was sent the same new prompt
  got the same answer.
- **A tool's message is stored where a compaction in a later, killed run removed it.** The run that enqueued it had
  failed on the tool's result, and the message was lost.
- **An edited prompt keeps its new text in the thread after a killed run.** Where a person edited a prompt, and that
  run or one before it was killed before its save, the old text could come back in the stored thread, or the turns the edit had
  replaced could stay. That was so where the prompt had got no answer, where a compaction had dropped it from the
  resumed history, and where the run before had failed after a tool call. The thread now holds the new text, once, and
  what it replaced is gone. After such a failed run, a prompt posted ahead of another also keeps its own id, and a
  message that a tool enqueued in the killed run is stored. That takes a `run_store=` and a signed-in user, and a thread
  already stored wrongly is not changed.
  Known limits: a run resumed after such an edit can still send the model the old text beside the new one, until the
  client posts the whole thread. After a compaction, the answer of a killed run that was never sent the prompt can
  also be lost, and an edit can be lost with its answer where the client posted the whole thread to the next run and
  that one was killed too: the old text and its answer stay. Where a compaction keeps a single message, an edited
  prompt can stand above the answer to its old version. Also after a compaction, where a prompt was sent to a
  killed run, then again with a new one to a second killed run, and that new one is sent again, the first run's answer
  or tool step can be lost, or stand above its prompt. See [Which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).
- **A client that rejoins a run sees the charts and surfaces that opening the thread shows.** What
  `thread_activity_source=` returns was missing from the messages a rejoin starts with, also for a client that
  had them on screen. They are now in their places there, as on `threads/<id>/`. One the run itself draws
  shows once, where the run draws it, or in its earlier place where an earlier turn drew it first. So the source is
  now also asked when a client rejoins a run, with the thread that run began on as `messages`. If it raises, the
  error is logged and the replay goes on without its charts. Without a source, a client that rejoins a later turn
  still loses a chart an earlier turn pushed, and with one, a patch other than a `replace` that a later turn
  sends such a chart is applied twice on a rejoin. See [Putting a pushed chart back on
  reload](https://artui.github.io/django-ag-ui/charts/#putting-a-pushed-chart-back-on-reload).

### Changed

- **A turn that only another branch holds leaves the thread on a resume**, unless the resumed run's history was
  compacted or that run was killed before the model answered. Some of them stayed before.
- **One of several prompts sent in one turn can be sent again to a resumed run**, and cuts the thread there. It
  ended in `RUN_ERROR` unless it was the last. The model still reads the whole turn ahead of it.
- **A stored prompt that is posted ahead of a new one with other files replaces the stored one**, and what followed
  it leaves the thread, as when its text is edited. It kept its place, its files and its answer before.
- **After a compaction, a prompt that it removed is refused in more cases**, because the thread no longer loses the
  id it is told by. See [Which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).

## [0.133.0] — 2026-12-26

### Fixed

- **A resume is no longer misled by two answers that read the same.** Where the resumed run's answer was
  worded like another one in the thread, such as a short "Done", the run could be taken as stored when the
  thread did not hold it. Going back to an answer that a Retry had replaced then left the other branch and its
  turns in the thread, and resuming a killed Retry that had called a tool stored the thread without the call and
  its result. In both the thread now follows the resumed run. That takes a `run_store=` and a signed-in user,
  and a thread already stored wrongly is not changed.

## [0.132.0] — 2026-12-26

### Fixed

- **A resume no longer stores a tool result without its call.** Where another branch was stored over the thread
  of a run that had answered a question or an approval, and both had been sent the same prompt, a resume of
  that run stored the result and lost the call before that prompt. A client that then posted the whole thread got a
  `400`. The call now comes back before its result, with the prompt that led to it. A result that
  a resume would add, and whose call neither the thread nor the resumed run's history holds, is dropped. A
  thread that already holds a result without its call is not changed.
- **A resume keeps what a tool enqueued in a killed Retry.** Where a client sent a stored prompt again, and that
  run was killed before its save, the message its tool had enqueued was missing from the thread once a later run
  was resumed. That was so after a compaction in a second killed run, and also without either where both answers
  read the same. With a `run_store=` and a signed-in user the message is now stored once and in its place. Where the
  compaction removed that run's answer, the message follows the answer the thread already had. To tell, a resume
  now also reads the whole log of the last run it finds in the thread, unless the resumed history still shows
  what that run did. With only a `step_store=`, for an anonymous caller, or once the log is pruned, the
  message can still be lost.
- **A branch from before a prompt's image changed shows the image its model reads.** Where a prompt was sent again with
  the same text and another image, a resume of a run from before that still showed the new image in the thread, with
  only a `step_store=`, and with a `run_store=` where the prompt was an image with no text or both answers read the same.
  The thread now shows the image that run was sent, or none where it was sent text alone, and the new one again when
  the run that was sent it is resumed. With a `run_store=`, going back and forth between two such branches could also
  leave the turns of one in the thread of the other, which no longer happens. A linked file is covered for runs sent
  it from this release on, whose request records a digest of its address.
  Known limit: with a `run_store=`, where several prompts were posted together, one ahead of the last that is only an
  image sent as bytes can drop out of the thread. See [Which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).

## [0.131.0] — 2026-12-26

### Fixed

- **Rejoining a run shows its messages as they were.** They could come out of order, twice or without their
  text, or the browser could refuse the whole replay. It happened mostly where a run drew over an earlier
  message, called a tool from one, added text to one or answered an earlier call. A few cases are left, and logs
  written by an older release replay as before. See [Where the messages can
  differ](https://artui.github.io/django-ag-ui/detached-runs/#where-the-messages-can-differ). A chart or thought
  removed on its own from the stored thread still shows until the log is pruned.
- **A tool's view from a failed run stays in the thread after the next turn.** Where the model had thought before
  it called the tool, the next run dropped the view from the stored thread, and a client that loaded the thread or
  rejoined the run lost it. This happened with a client that posts its reasoning messages, as `@ag-ui/client` does.

### Changed

- **Each run's log now holds a copy of the thread the run began on**, without inline file bytes, so logs grow
  with the thread. Deleting a thread does not delete the copy. It goes when the log is pruned, which happens
  only if you schedule `manage.py agent_store_prune_run_logs`. See [What a run's log
  keeps](https://artui.github.io/django-ag-ui/detached-runs/#what-a-runs-log-keeps).
- **An event stream of `threads/<id>/events/` sends the whole run whatever `after` says**: one snapshot of the
  thread the run began on, then every event. The JSON page still starts after `after`.
- **A client that rejoins a run drops the activities the server does not send.** A pushed chart goes unless it was
  posted to the run or is in the stored thread, also when a `thread_activity_source=` returns it. Reading the
  thread again brings that one back.
- **Code that reads the run log finds a new entry after `RUN_STARTED`**, a `CUSTOM` event named
  `ag_ui.thread_before_run`. The events route sends it to nobody, so the `seq` numbers it returns have a gap.

## [0.130.0] — 2026-12-26

### Fixed

- **An approval runs its call once on a mount with only a `step_store=`.** Two approvals of one call sent
  at the same moment both ran it, posted or resumed, and one resumed again later ran it again, also after
  the call had failed or been denied. The request now claims the approval in the step store before its run
  starts, also through a `ScopedStepStore`, and for an anonymous caller whose step store records them. A run
  that ends before the call starts gives the approval back, and the claim of a killed worker lapses after
  the run timeout, or after 30 seconds without one.
- **Two answers are refused that were taken before**, on such a mount. One for a call that has been
  answered, or that another request is answering, gets the `404` "no call is held for that answer", which
  names the call in `calls`; a resume of it used to run the call again. One sent under a `runId` that the
  store already holds gets the `409` "that run id was used before", and takes no approval; it used to end
  in `RUN_ERROR`. A step store of your own without django-spec-agents' `ApprovalClaiming` methods still
  runs two approvals sent at the same moment, and an anonymous caller whose step store records nothing is
  not checked. See
  [One approval runs a call once](https://artui.github.io/django-ag-ui/tool-approval/#one-approval-runs-a-call-once).
- **The prompt of a killed run is no longer taken for one of another branch that reads the same.** Where a resume
  of that run cut a turn from the thread, and the prompt of that turn said the same, the run's own prompt was stored
  under the id of the one that was cut.
- **In a thread whose every run was killed, a prompt posted ahead of another in one post keeps its own id.** Such a
  thread holds nothing yet. This needs a `run_store=` and a signed-in user. With only a `step_store=`, or where the
  killed run had failed after a tool call, the prompt still gets an id the server made. Either way it is stored
  without its `metadata` or inline files.
- **A resume no longer drops stored turns because a run's words match an earlier one.** After a compaction
  that left a run with no prompt, public tool call or tool result, a resume found the run's turn by what it
  said. A run that was never saved could so count as an earlier turn that said the same, and the turns after
  that one were lost. They now stay, unless the run's log shows which turn is the run's.
- **An older saved run told only by its words keeps the turns after it.** That is so with only a
  `step_store=`, for an anonymous caller, or once the log is pruned: the thread keeps turns the resumed run
  never saw, where it dropped them before. With a `run_store=` and a signed-in user they are dropped as
  before. See [which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).
- **A resume stores what a tool enqueued in a run that was killed before its save.** A message sent with
  `RunContext.enqueue` was lost from the thread when a compaction in that run removed it, or when the run
  was killed before the model answered it, although the person had seen it. With a `run_store=` and a
  signed-in user it is now stored as the activity it streamed as, in its place and once, as the run's log
  holds it, also when that run is resumed again. Where a prompt sent again to a later killed run cut the thread
  at the run or before it, the message is dropped with the run's other steps. After a compaction it can also be lost
  where the run was sent a stored prompt again and a second run after it was killed too. A resume of an unsaved run now
  reads that run's whole log, where it read its start.
- **Without the run's log, such a message is still not stored.** That is so with only a `step_store=`, for
  an anonymous caller, or once the log is pruned. See [conversation
  persistence](https://artui.github.io/django-ag-ui/concepts/#conversation-persistence).

### Changed

- **The `django-spec-agents` floor is 0.69.0**, in the core dependency and in every extra that names
  it. That release lets one run claim an approval, and tells a parent of a refused work item once.

## [0.129.0] — 2026-12-26

### Added

- **The skill editor shares a stored skill and takes it back.** `PATCH skills/editor/<id>/` takes
  `{"scope": "shared"}` or `{"scope": "personal"}` where the policy has django-spec-agents' `place`
  beside `scope`. A name taken there, a reserved name, a flagged text and a refusal from `place` are
  each a `400` with the `field`, and a scope the caller may not write is a `403`. Each skill then
  carries `scopes`, the scopes this caller may move it to, and the list carries `createScopes`, the
  scopes a create may name, the default first. `POST` takes an optional `scope`; `PUT` ignores one. A
  policy without `place` sends neither key. A move sends no `ag_ui.skills_changed`, so a page reads
  the list again after one. See
  [Sharing a skill and taking it back](https://artui.github.io/django-ag-ui/user-skills/#sharing-a-skill-and-taking-it-back).
- **The mount passes on the policy's `place` and `name_taken`.** The editor refuses a name that
  `name_taken` says is taken with a `400` on `name`, the authoring tools refuse it too, and their
  `create_skill` takes a `scope` where the policy can place a skill.
- **A connector call says whether the caller may always allow its tool.** The `connector` metadata of a
  `TOOL_CALL_START` and of its approval interrupt carries `canAlwaysAllow`: the policy's
  `can_always_allow` for that tool, and `false` for a caller `can_write` refuses. An approval card can
  now leave out an "Always allow" that the save would answer with a `403`. The policy is asked once a run
  for each tool offered from a connector the caller may edit, off the event loop, so a `can_always_allow`
  that queries adds that many queries to a run. A widget's own requests do not ask for it. If it raises,
  the error is logged, the key is left out and the run goes on. A connector's view and
  `ag_ui.connectors_need_connect` do not carry the key. See
  [where a call came from](https://artui.github.io/django-ag-ui/connectors/#in-a-run).

### Fixed

- **A skill deleted while an editor request runs is a `404`.** A `PUT` or a `PATCH` that had found the
  skill before another request deleted it ended in a server error.
- **An answer posted with its earlier prompt no longer drops the call from the thread.** A resume may
  post a stored prompt again beside the result of the call the run waits on, without the message that
  makes the call. The run took the answer, but the save cut the thread at the prompt and stored the
  result without its call, so the stored thread posted back with a new prompt answered `400`. The save now
  follows the run: a prompt the run goes on past keeps its place and what follows it, also when it is
  posted before a new prompt. If its text was edited, the new text is stored in that place only where the
  post answers the call: with no answer in the post, an edited prompt still replaces the stored one and
  what followed it. A prompt that is really asked again still cuts the thread at it, and a result posted
  with it no longer stays without the call that was cut. Where that run was killed and a compaction dropped
  the answer from its history, the call still stays, without its result, as in 0.128.0.
- **Threads already stored without the call are not changed.** Posted back whole, such a thread still
  answers `400`, which names the call in `calls`: leave that call's result out of the post, or resume the
  thread's last run.
- **A prompt edited in a run that was killed before its save is stored with its new text.** When a stored
  prompt was sent again under its id with new text and that run was killed, resuming it stored the old
  text, with or without a compaction. Where a compaction had left the prompt out of the run's history, the
  old answer stayed too, followed by the edited run's steps. On a mount with a `run_store=`, for a signed-in
  user, the resume now takes the prompt from the run's log: it replaces the stored one and what followed
  it, and the run's steps come after it, as when a run saves itself. A resume reads the log for this only
  when its history says a stored prompt otherwise than the thread does, or was compacted. One case is left:
  where the run before that prompt failed after a tool call, the killed run is taken for a saved one, and
  the prompt can keep its old text or its old answer.
- **With only a `step_store=`, for an anonymous caller, or once the log is pruned, such a prompt still keeps
  its stored text.** Threads already stored with the old text are not changed. See [which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).
- **A prompt posted again to killed runs no longer costs the thread its earlier turns.** When a prompt was
  sent to a run that was killed, and sent again to a second one that was killed too, a compaction could leave
  that prompt first in the history, and the next resume dropped the answered turns before it. On a mount with a
  `run_store=`, for a signed-in user, the thread keeps them, and the prompt is stored once. An edit still drops
  what followed the prompt. Turns already lost are not brought back.
- **Every prompt of a killed run is stored under its own id, whatever order they were posted in.** When one post
  held a stored prompt and a new one, a resume of its killed run could store one of them under an id the server
  made, keep the old text of an edited one, or lose the new one. Each is now stored once, with the text it was
  sent, where a run that saves itself stores it: a new prompt posted ahead of a stored one goes before it.
  This needs the same mount. Threads already stored are not changed. A resume of a saved run reads the run's log
  no more often than before; one of a killed run, or of a run that the thread no longer holds, now reads it
  without a compaction too.
- **After a run that failed after a tool call, a prompt sent before the resume is not always stored so.** The
  killed run is taken for a saved one, and one killed run is enough. A prompt ahead of the last one in its
  post, or the prompt of a run that failed just before it, can get an id the server made or be stored twice.
  0.128.0 does the same.
- **One order can still lose a new prompt.** When it was posted ahead of a stored one to a run killed before
  the model answered, and the stored one alone was then posted to a second such run, the new one is not
  stored: the thread reads as it does after a saved run that failed.
- **The turn of a killed run can still be lost, with no compaction.** The run resumed one before the thread's
  last run. One killed run is enough: it was sent a later stored prompt ahead of a new one, and the next run,
  which was saved, was sent that stored prompt again, edited or as its last. Where the next run was killed too,
  that can happen when it was sent the stored prompt unedited ahead of a new one, or edited or as its last
  where the first had got no answer. The new prompt of the first run and what followed it are then not stored. Where the
  first run was compacted, the next one ends in `RUN_ERROR`, and a resume of that one gets a `404`.
- **A killed run no longer stores a tool result without its call.** Where a run failed after a tool call, and a
  prompt was then edited beside a new one in a run that failed too, the next run's first request held that
  result. The edit cut the call, so a resume of that next run, once it was killed, would have stored the result
  alone, and the stored thread posted back whole would have answered `400`. The result is now left out with its call.
- **A resume of a killed run can still store the thread wrongly in other cases**: where a stored prompt was sent
  again with another file as bytes or held only such a file, where one was edited after a compaction, where one
  that got no answer was edited after a later run was killed, where the run answered a prompt sent again in the
  words of a stored turn, and where nothing was stored yet and only the last prompt of a killed post was sent
  again. A message that a tool enqueued can be lost after a compaction and two killed runs. See [which run a
  resume continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).
- **A prompt posted again after a compaction is stored once.** A stored prompt posted beside a new one, to a run
  that was killed, was stored a second time under an id the server made. It now keeps its id and its place, on
  the same mount. Prompts are told apart by id, so two that say the same are both stored. Copies already stored
  stay.
- **A replay keeps the text of an earlier message a new call names.** When a run answered a call of an
  earlier turn and then started a call whose `parentMessageId` was a later message with text, the saved
  run replayed that message with the call and without its text. The stored thread always had the text.
- **An answer whose interrupt id lacks `int-` no longer uses up the parked run.** An entry of `resume[]`
  that named the call, `c1` in place of `int-c1`, passed every check, and the run it started ended in
  `RUN_ERROR`. The thread then no longer waited, so the correct answer had nothing to answer. The request
  now gets a `400` whose `interrupt_ids` lists those ids as they were sent, for an approval, a denial and a
  cancelled answer, in a resume and in a post of the whole thread. Nothing runs or is queued, not even for
  a correct answer beside it, and the call stays open. Such an answer never worked, so a client that sends
  back the interrupt's own `id` sees no change. See [custom
  clients](https://artui.github.io/django-ag-ui/tool-approval/#custom-clients).
- **An invalid answer no longer uses up the parked run.** An entry of `resume[]` with no payload, with an
  `approved` that is not `true` or `false`, with `editedArgs` that is not an object or a `reason` that is
  not text, and two different answers for one interrupt id, passed every check, and the run they started
  ended in `RUN_ERROR`. On a mount with a `run_store=` the correct answer then had nothing to answer. Such
  a request now gets a `400` whose `interrupt_ids` lists those ids, in a resume and in a post of the whole
  thread. Nothing runs or is queued, not even for a correct answer beside it, and the call stays open. A
  mount with only a `step_store=` answers the same `400` in place of the stream that ended in `RUN_ERROR`.
  An invalid answer for a call that is not held gets it too, where it got a `404`.
  The same answer sent twice is still taken once. A plain approval beside one whose `editedArgs` equal
  the arguments the call is held with was taken as one answer; it is now two. See [custom
  clients](https://artui.github.io/django-ag-ui/tool-approval/#custom-clients).
- **With only a `run_store=`, a denial of a call that ran is refused too.** While the thread did not wait,
  such a denial was taken, and the model was told that a call which ran had been denied. A denial, or a
  cancelled answer, posted with the whole thread now gets the `404` "no call is held for that answer", with
  the call in `calls`, where the log of the thread's last run, or of a run it answers, holds the call's
  result. That is so after a run that finished and after one that failed. This lifts the limit that the
  entry on denials below states for such a mount. A call still open after a stop or a timeout, in its tool
  too, can be denied as before. A request with no denial reads nothing more, and neither does a mount with a
  `step_store=`.
- **A run store cannot always show that a call ran.** Once its log is pruned, or when the thread went on with
  a run whose `parentRunId` does not lead back to the one that ran the call, the denial is still taken. See
  [which denials are refused](https://artui.github.io/django-ag-ui/tool-approval/#custom-clients).
- **The connectors editor answers a `PATCH` with what is stored.** It saved `enabled` and built its
  answer from the row it had read before, so after a `PUT` in between it showed the old name and tool
  lists. It now reads the row again after the save, from the database it wrote, as a `PUT` now does
  too. A connector removed before that read answers `404`, "not found".
- **A `PUT` on a removed connector whose URL is now refused answers `404`.** A connector removed
  while the `PUT` ran was validated as a new one, so where the URL policy had come to refuse its URL
  the answer was a `400` on `url`.
- **A thread that holds an unanswered prompt can be posted back to an earlier run.** After a provider error, a
  post of the whole thread and a new prompt to the run before the error was refused with "Message <id> was
  compacted out of the history this run resumes", although nothing had been compacted. A stored prompt was
  refused whenever the resumed history lacked it, also when it was posted after that run. Such a post is now
  accepted, and so is an edit of a later prompt sent to an earlier run. The prompts are stored once, in the
  order they were posted, also when the run is killed and then resumed, on a mount with a `run_store=` and for a
  signed-in user. A killed run's own turn stays ahead of a prompt posted after it. One order can still
  lose a new prompt: ahead of an answered one, in a post to an older run that is then killed.
- **A prompt a compaction dropped is still refused, with the same message.** So is one where the thread cannot
  tell: when it does not hold the resumed run and that run's history was compacted, or when it holds nothing of
  that history and the prompt or a later one was answered. See [which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).

### Changed

- **Resuming a run that the thread does not hold and that the model never answered keeps the later turns.** 0.128.0
  dropped every turn saved after the last run it shares with the thread. On a mount with a `run_store=`, for a
  signed-in user, they now stay, also without a compaction. A run
  the model had answered still drops them where its history holds no compaction. This reaches only a host whose
  own client resumes an older run: `agents-web-components`, since 0.42.0, offers Resume on the thread's newest
  run alone. See [resuming a run](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).
- **The skill editor's `PATCH` takes exactly one of `scope` and `enabled`.** A body with neither was
  already a `400`, and no longer says `"field": "enabled"`. One with both is now a `400`, where `scope`
  used to be ignored.
- **A `POST` to the skill editor no longer ignores a `scope`.** A policy that cannot place a skill
  refuses any but the one `new_skill` gives, with a `400` on `scope`.
- **The `django-spec-agents` floor is 0.68.0**, in the core dependency and in every extra that names
  it. With it, saving, enabling or disabling a skill over HTTP no longer undoes what was written since
  the skill was read, and signing out of a connector while its token refreshes is no longer undone.
  Read its Breaking notes if your own code calls `update_skill`, `enable_skill` or `disable_skill`, or
  changes the `url` or `shared_credential` of a saved connector.

## [0.128.0] — 2026-12-25

### Fixed

- **A save in the connectors editor no longer turns a connector back on, or brings a deleted one
  back.** A `PUT` wrote every field of the row it had read, and it may wait on the remote server
  before it writes. A `PATCH` that turned the connector off in that time was undone, and a
  connector removed in that time was inserted again, after its credentials were revoked. A `PUT` now
  writes only the name, the tool lists and `updated_at`, and answers with the `enabled` that is
  stored. A `PUT` or `PATCH` on a row removed since it was read answers `404`, "not found"; the
  `PATCH` raised before. A connector model that sets another field in `save()` or `clean()` no
  longer has it written by a `PUT`.
- **A connector added in the editor records who added it.** Nothing set `created_by`, so a team
  connector kept no trace of it. A `POST connectors/` now sets it to the signed-in user before
  `can_write` is asked, so a policy can read it there. A value your `new_connector` sets is kept.
  An anonymous create leaves it empty, and so does a caller your `get_user` returns that is not a
  saved instance of your user model. No answer carries it. Connectors added earlier stay empty.
- **A resume that answers a call but names an earlier run no longer uses up the parked run.** On a mount
  with a `run_store=` and a `step_store=`, a resume of a run that had ended, sent while the thread waited
  on a later one, was taken with its approval, denial or result: it ended in `RUN_ERROR` or left the
  answer out, and the correct resume then got a `404`. It now gets that `404`, "no resumable run", itself.
  Nothing runs or is queued, and the call stays open. A resume of an earlier run that answers no waiting
  call goes on from that run as before.
- **A denial of a call that is not open no longer uses up the parked run.** An answer that approved a held
  call and denied, or cancelled, one that had already run was taken, in a resume and in a post of the whole
  thread. It ended in `RUN_ERROR`, and the held call could not be answered any more, or the model was told
  that the call that ran had been denied. A denial now gets the `404` an approval gets, with the calls in
  `calls`, only where the server's record shows that the call is not open; nothing runs or is queued, and a
  held call stays open. In a resume of a parked run that is a call the run did not leave open. In a post of
  the whole thread, while the thread waits, it is a call the thread does not wait on, the browser's own tools
  excepted; at any other time it is a call the step store holds a result for, other than a denial. A denial on
  its own, posted with the whole thread, is checked the same way. A new prompt posted with a refused denial is
  neither read nor stored, as with a refused approval, and has to be sent again. With only a `run_store=`, a
  denial posted with a thread that does not wait is taken, even of a call that ran: a run that was stopped or
  timed out is recorded as one that finished. Every other denial is taken as before. See [which denials are
  refused](https://artui.github.io/django-ag-ui/tool-approval/#custom-clients).

### Changed

- **The `error` of that `404` reads "no call is held for that answer"**, since it now names denials too. It
  read "no call is held for that approval".

### Security

- **Only an editor changes a credential everyone uses, however the host says it is shared.** Setting
  or removing a connector's credential on `authorize/` and `callback/` now follows
  `credential_holder()`: when it answers `SHARED`, a caller the policy's `can_write` refuses gets a
  `403` on each step, and the stored credential stays as it is. **If your connector model overrides
  `credential_holder()`, upgrade.** A connector held by the requester or by a named agent works as
  before.
- **`sharedCredential` follows `credential_holder()` too**, in both connector lists and in a tool call's
  `metadata`, so a client no longer offers such a connector's sign-in to someone who may not use it. A
  `PUT` compares its `sharedCredential` with the same value, so echoing the listed one saves.

## [0.127.0] — 2026-12-25

### Fixed

- **A call that asks again is asked with its `APPROVAL_PROMPTS` phrase.** When a tool raised
  `ApprovalRequired` again once approved, the second approval request carried no phrase, after a
  post of the whole thread and after a resume. It now carries the one the first request did. A
  phrase the tool gave itself still wins, and a tool with no entry still gets none.
- **A resume no longer saves a tool result it dropped.** A resume may post a result for a call the run
  it resumes is not waiting on. The run left the result out, but the save wrote it into the thread, and
  where no message there makes the call, the stored thread posted back with a new prompt answered `400`,
  or raised `ValueError` before 0.126.0. The save now leaves it out too. A result that answers a call the
  resumed run holds is saved as before, and the results inside stored activities and sub-agent messages
  stay.
- **A thread that already holds such a result is not changed.** Posted back whole, it still answers
  `400`, which names the call in `calls`: leave that call's result out of the post, or resume the
  thread's last run.
- **A resume of a parked run approves only calls that run holds for approval.** A resume that approved
  a call waiting for its result ran the tool again, and one that approved a call that had already run,
  beside one still held, ended in `RUN_ERROR` and used up the parked run, so a correct answer then got a
  `404`. Both now get the `404` an approval posted with the whole thread gets, "no call is held for that
  approval", with the calls in `calls`. Nothing runs or is queued, and the run stays parked for a later
  answer. Results, denials and approvals of held calls work as before, also mixed in one resume.
- **A prompt typed in a run that was killed before its save is stored by the resume, also after a
  compaction.** A resume rebuilds such a run from its last step snapshot, and where a compaction in that
  run had left the prompt out, the thread was stored without the person's own message. On a mount with a
  `run_store=`, for a signed-in user, the resume now takes it from the run's log and stores it once, in its
  place, and so for each unsaved run in the same thread that one had resumed. A run that a later resume
  cut from the thread gets its prompt back the same way. The model still reads the compacted history.
  Only a resume of a compacted run its thread does not hold reads the log.
- **Some prompts are still lost, and none lost before is brought back.** With only a `step_store=`, for
  an anonymous caller, or once the log is pruned, nothing holds the prompt. Give the mount a `run_store=`
  to keep a signed-in user's prompts for as long as the run's log is kept. A file sent as bytes is stored
  only if the run was queued. A prompt sent again under its stored id to a run that was killed keeps its
  stored text. See [which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues).

## [0.126.0] — 2026-12-25

### Fixed

- **Resuming a run that was killed before its save no longer stores a tool's message as the user's.**
  A tool can hand the model a message with `RunContext.enqueue`. A run that saves itself stores it as
  the activity it streamed as, but the step snapshots of a run did not tell it from a typed prompt, so
  a resume of a run that was never saved added it to the thread as words of the user. The snapshots now
  carry a mark for it, and the resume stores the same activity, once and in its place, also after a
  compaction that kept the message. Two limits stay: the message is not stored if a compaction in
  that run removed it, or if the run was killed before the model answered it. With a
  `StepPersistence(capture_frontier=True)` of the host's own, one the model had not answered can
  still be stored as the user's.
- **Messages already stored as the user's are not changed**, and the snapshots a run saved before this
  release have no mark, so resuming such a run stores its tools' messages as before.
- **A tool that raises `ApprovalRequired` again once approved can be approved again with one store.**
  Since 0.125.0 the second approval, posted with the whole thread, answered `404` on a mount with only
  a `step_store=` or only a `run_store=`, and for an anonymous caller whose step store records them, so
  the call could only be denied. The server now reads from either store that the call is held again. A
  call that ran, or failed, once approved is still refused. On a mount with only a `run_store=`, a call
  already held a second time when you upgrade still answers `404`, since the log 0.125.0 kept does not
  name the run before: it can only be denied, or asked for again. See [Custom
  clients](https://artui.github.io/django-ag-ui/tool-approval/#custom-clients).
- **A resume can approve such a call again with only a `step_store=`.** Resuming the run that asked again
  answered `404` unless the mount had both stores, and for an anonymous caller. The call now runs, or the
  model reads the denial, and a call that waits for a result once approved takes it. A resume of a run
  that failed or was cut off after the approval still runs nothing. As for a first approval by a
  resume, `editedArgs` still need a `run_store=` and a signed-in user: with only a `step_store=`, post the
  whole thread to change the arguments. See [Conversation
  persistence](https://artui.github.io/django-ag-ui/concepts/#conversation-persistence).
- **Such a call keeps the arguments an earlier approval edited.** With both stores, a second approval
  used to run the arguments the model had given, though the person was asked about the edited ones, by a
  resume as well. The call is now held with the edited arguments, and an approval without `editedArgs`
  runs those. A call already waiting again when you upgrade, after an edit, may still run with the
  arguments the model gave: to be sure of them, deny it and ask again.
- **A queued approval posted with the whole thread runs only while the thread still waits for it.** On a
  mount with a `firing_queue=`, a detached start that approves a call now claims the run that holds the
  call, as one served directly and a queued resume already did. Where another answer has taken that run
  in the meantime, the approval is refused and nothing is queued: with a `404`, or a `409` while the
  thread has a run in progress.
- **A posted tool result with no call before it answers `400`, not a server error.** A thread cut in
  the wrong place raised `ValueError` out of the request, and on a mount with a `firing_queue=` a
  detached start answered `200` for a run that then failed in the worker. The `400` names the calls in
  `calls`, beside `error` and `thread_id`, and nothing is claimed, saved, queued or streamed. A resume
  may still send a result without its call, as before.

## [0.125.0] — 2026-12-25

### Changed

- **The `django-spec-agents` floor is 0.66.0**, in the core dependency and in every extra that names
  it. A work item's end is now recorded when its own run stops, not when its job returns, so **a host
  that raised its `settle_stranded_work` `timeout` for 0.124.0 can lower it** to the one
  `run_work_item` has. Allow for two things. A run that fails before its first step is still recorded
  only when the job returns, so a sweep in between can tell its parent twice. And the reply to refused
  work, or to work settled as stranded, now runs to its first stop where it was cut off, so a
  `settle_stranded_work` sweep can last as long as that reply. See [What a worker finishes before its
  job returns](https://artui.github.io/django-ag-ui/detached-runs/#what-a-worker-finishes-before-its-job-returns).
- **A named agent's run is no longer offered the tools that write a skill**, which the new floor
  brings: with `skill_authoring=True` it gets only `list_skills`. A skill write that was waiting for
  approval in such a run when you upgrade is not made.

### Fixed

- **A thread resumed on a worker by an answer now reads the rest of its mail.** This affected a thread
  whose run, inside `AGUIHeadlessRunner.run_to_first_stop` or `start_from_sync`, parked on a question
  that was answered before the run's end was recorded. The wake at that end resumed the thread and kept
  its other messages from the resumed run, and nothing woke it for them afterwards. So a child's report
  that was waiting beside the answer went unread until the thread's next run. The thread is now woken
  once more when the resumed run has stopped, unless that run failed.
- **Such a thread no longer gets the answer twice** when the resumed run lasts more than 30 seconds.
- A job can last one run longer for this, also past its own `timeout`. A thread answered in a browser,
  or after its run had parked, was not affected.
- **Resuming a run with the answer to a browser tool call no longer drops the call from the thread.**
  A run that ended waiting for a tool the browser runs keeps a step snapshot from before that call. A
  resume of it that posted the result stored the thread as far as the snapshot went, so the result
  followed without its call, and a message a tool had enqueued before the call was gone too. It
  happened with or without a compaction, wherever the waiting run had not parked. A resume
  that answered an approval lost the call the same way. Both now keep the stored thread up to the
  call. Posting the whole thread instead of resuming was not affected. **Messages already lost are
  not brought back.**
- **The model now reads the answer a resume carries, and an approved call runs.** This affected a resume
  of a run that had ended waiting for a tool the browser runs or for an approval and that no run store
  showed as waiting: every browser call of a connected client, and every approval on a mount without a
  `run_store=`. The history it ran on ended before the call, so the model never saw the browser's
  result, and an approval or a denial ended in `RUN_ERROR`. Where the call was the run's first step, the
  resume answered `404`. The server now records what a run was left waiting on in its step store
  and resumes from there. An approval runs only the call that run held, with the arguments the model
  gave it. One with `editedArgs` still ends in `RUN_ERROR` on this path. A call whose id an earlier
  turn had answered takes its answer too. Parked runs, and resumes and forks that answer nothing,
  are otherwise as before.
  **A run that ended before the upgrade has no such record**: answer its browser calls, or deny a held
  one, by posting the whole thread. An approval of such a run is covered by the next entry. See
  [Conversation persistence](https://artui.github.io/django-ag-ui/concepts/#conversation-persistence).
- **An approval posted with the whole thread runs only a call the server recorded as held.** The call's
  id, tool and arguments are now compared with what the mount's step store or run store holds for that
  user and thread. An approval of anything else runs nothing, leaves the thread as it was and answers
  `404` with the calls it could not match; `editedArgs` still works. What a host will notice:
    - An approval counts once. Sent again after the call has run, it answers `404`, where the call
      used to run a second time.
    - An approval sent while the thread has a run in progress answers `409` with that run's id, on a
      mount with a `run_store=`.
    - **Where approvals are checked, a tool that raises `ApprovalRequired` again once approved can be
      approved again only with both a `step_store=` and a `run_store=`, by a signed-in user.** With one
      of the two, the second approval answers `404`; it used to run the call.
    - **A call held before the upgrade on a mount with a step store and no run store can no longer be
      approved**, so the person has to ask again. The same goes for an anonymous caller whose step
      store records them. A run parked in a run store is not affected.
    - An anonymous visitor whose step store keeps a record for each browser session now gets the session
      cookie with the answer to the first run. Without a conversation store it was never sent, so the
      next request could not reach that run's record.
    - **Mounts that keep no record of the caller work as before, without the check**: those with no store
      or only a `conversation_store=`, and anonymous callers unless the step store records them. See
      [Which approvals are
      checked](https://artui.github.io/django-ag-ui/tool-approval/#which-approvals-are-checked) for
      how to turn it on.
- **A message a tool enqueued is stored when a later compaction in the same run removes it.** The save
  took a run's messages from what its history still held, so a note enqueued before the compaction was
  missing from the thread after a reload. With `SummarizingCompaction(keep_user_messages=True)` it was
  stored ahead of the steps it followed, and with two or more notes one could be stored as a message
  of the user. A run that compacted now stores each delivery once, as it streamed and where it
  streamed.
- **So are the run's other messages from before the compaction.** Tool calls and their results were
  already kept. An answer the run gave between its steps could be lost, and so could the reasoning and
  text beside a private tool's call, and an app or a file it showed. **Notes and messages already lost
  are not brought back.**
- **A resume no longer drops stored turns where two answers or prompts read the same.** It happened
  to a resume of a run whose compaction had removed the run's own prompt, with any strategy, and left no
  public tool call or result of it. Its "Done." was taken for an earlier turn's "Done.", and every stored message after
  that one was dropped, up to five turns in one resume. Such a run is now looked for from the end of the
  thread, and where several stored turns say what it says, every stored turn is kept. Resuming an older
  saved run then keeps the turns after it as well, where they were dropped before. One case is left: a
  run that was never saved, left with nothing but words that exactly one earlier turn also said, still
  counts as that turn, and the turns after it are dropped. See [Which run a resume
  continues](https://artui.github.io/django-ag-ui/concepts/#which-run-a-resume-continues). **Turns
  already lost are not brought back.**
- **An unsaved prompt that only reads like a stored one is stored.** A resume of a compacted run that was
  never saved could leave out a prompt with the text of one stored since: one with another file, one typed
  again, or one that ends in `[...]`, as a copy the compaction shortened does. A prompt whose id the
  history lost is still taken for a stored one when both its text and its files are the same.

### Documentation

- **The mentions guide says how to leave the open conversation out of `#`.** From
  `@artooi/agents-web-components` 0.59.0 a mention search also sends `thread`, the id of the
  conversation the person is in, which a source reads as `request.GET.get("thread")`. The key is
  optional, may name a conversation the server does not know, and is a claim from the browser, used
  only to leave a row out. The guide's conversations source now does so.

## [0.124.0] — 2026-12-24

### Fixed

- **A reply that a worker's run starts in another thread is finished instead of cancelled.** When a
  child's report woke the thread that asked, through a `WakingInboundQueue`, the reply ran on the
  worker's event loop and was cancelled as the job returned. `AGUIHeadlessRunner.run_to_first_stop`
  now returns only once every run started inside it has ended or parked: a woken thread, a child
  session, and whatever those start in turn. A runner with a `queue=` still enqueues.
- **Such a reply has its whole `timeout`.** A run started while the one that started it was still
  going ended by that one's deadline, so a child that reported late could leave the reply only the
  seconds it had not used itself.
- **What changes beside that:** `run_to_first_stop` and `start_from_sync` may return later, by as
  long as the runs they started take, so give a worker's own time limit room for that. Once the job
  has run for its `timeout`, a run it started can start no other: `start` raises `RuntimeError`, and
  a wake's message stays queued for the thread's next run. So two threads that wake each other end.
- **If you schedule `settle_stranded_work`, raise its `timeout`** above `run_work_item`'s by the longest
  `timeout` of a run the item can start. A work item stays `running` until its job returns, so with
  the same `timeout` one that finished is marked `failed` while a long reply is still being written.
  See [What a worker finishes before its job
  returns](https://artui.github.io/django-ag-ui/detached-runs/#what-a-worker-finishes-before-its-job-returns).
- **`SummarizingCompaction(keep_user_messages=True)` no longer breaks a run or a later resume.** The
  option is off by default. pydantic-ai-harness marks each user message it keeps with a text where a
  message can carry metadata, and reading that text as a mapping raised. A run that compacted more
  than once ended in `RUN_ERROR` after its answer, and resuming a run whose history held a kept
  message failed outright. A message pinned with the harness's `pin()` failed the same way, with any
  strategy or none. Metadata that is a mapping still reaches the client, without the key the harness
  adds to it.
- **Each prompt is stored once when a run compacts several times with that option.** The kept copies
  could be taken for messages of the run, so the save would have added earlier prompts, and the run's
  own, again. A prompt sent twice is still stored twice.
- **Resuming a compacted run that was never saved no longer repeats a stored prompt.** With any
  strategy, a prompt left unanswered by a failed run, or a message a tool had enqueued, could be
  stored again when the next run compacted and ended before it was saved, and that run was then
  resumed. **Prompts already stored twice stay so.** See
  [Compaction](https://artui.github.io/django-ag-ui/compaction/#choosing-a-strategy).

## [0.123.0] — 2026-12-24

### Fixed

- **Resuming a compacted run that was never saved no longer loses stored turns.** Where a run
  compacted a thread and ended before it was saved, as when its worker was killed, resuming that run
  saved the thread without turns it still held: all of them after a summary, and those after the
  first prompt with a sliding window. The save now keeps every stored turn and adds what the run's
  history kept, then the new turn. A fork of such a run copies them too. The run's own prompt is
  missing where the compaction left it out, because it was never saved.
- **What changes beside that:** a resumed run counts as never saved when its history was compacted
  and the thread holds none of its prompts, tool calls or results. So a thread replaced by another
  conversation, and turns saved after such a run, are now kept as well, where a resume replaced them.
  A resume of a compacted run that was saved still drops the turns after it, and a resume with no
  compaction saves what it did before. **Turns already lost are not brought back.** See
  [Conversation persistence](https://artui.github.io/django-ag-ui/concepts/#conversation-persistence).

## [0.122.0] — 2026-12-24

### Fixed

- **A message to a deleted child session no longer starts a run.** A child runs with its parent's
  tools only, and those limits are stored with its conversation, so once that was deleted a wake
  started a run with every tool of the mount. A wake now starts nothing for a thread the mount's
  conversation store does not hold, and the message stays queued. That includes a thread that never
  ran and one whose first run failed before it was saved: save a conversation for a thread before
  you send its first message. A mount with no conversation store wakes every thread, as before. See
  [Child sessions](https://artui.github.io/django-ag-ui/detached-runs/#child-sessions).
- **A resumed run no longer saves the compaction summary in the thread.** Where a thread's stored
  conversation shared no message with the history a run resumed, because it had been deleted or the
  run that compacted it ended before it was saved, the resumed run saved the summary a compaction
  strategy had written for the model. That summary can repeat a system prompt a tool enqueued, which
  `MANAGE_SYSTEM_PROMPT` `'server'`, the default, keeps from the client. The saved thread now leaves
  it out in both modes, and so too a strategy's note of what it left out; the model still receives it
  on that resume. The next ordinary turn of such a thread runs without the summary, so the model does
  not know the turns it replaced. A resume that does share a message with the stored conversation
  saves what it did before. **Only new saves change: threads already saved keep the text.** See
  [Conversation persistence](https://artui.github.io/django-ag-ui/concepts/#conversation-persistence).

### Changed

- **The `django-spec-agents` floor is 0.63.0**, in the core dependency and in every extra that names
  it, for that rule. A `WakingInboundQueue` you build applies it to the agents named in its
  `conversations`, so name each mount that serves child sessions.

## [0.121.0] — 2026-12-24

### Fixed

- **A client that leaves while a run's end is being recorded no longer leaves the thread running.**
  The disconnect ended that write, so the thread read as `running` until its lease lapsed, although
  the run had completed or failed. The write now goes on, and the thread keeps the run's own
  outcome. A run waits for it at most 30 seconds: a run store that never answers no longer holds the
  run for ever, and giving up is logged on `django_ag_ui.agent`. See
  [Detached runs](https://artui.github.io/django-ag-ui/detached-runs/).
- **One bad mention id no longer refuses a source's other references.** Where a `MentionSource`'s
  `resolve` raised on one malformed id, such as a word or too large a number for an integer column,
  the agent was told that every reference of that source was not found. When a call with several
  references raises, each is now asked for on its own, and those that answer are kept; one that
  raises alone reads `not found or not permitted`. `resolve` can therefore be called more than once
  in a run: a source that is down costs at most 20 more calls. The failure is logged once for the
  source, and a cancelled run asks for nothing more. See
  [What the agent is told](https://artui.github.io/django-ag-ui/mentions/#what-the-agent-is-told).
- **An enqueued system prompt is no longer saved in the thread in `'server'` mode.** With
  `MANAGE_SYSTEM_PROMPT` `'server'`, the default, the live stream left out a system prompt a tool
  enqueued, but the saved thread held it, and `threads/<id>/` and the replay returned it to the
  thread's owner. The stored copy now follows the stream's rule, and a delivery that holds one
  beside other messages is saved as the `pydantic_ai_enqueued_messages` activity that streamed. Any
  other system prompt in a history a run resumes, such as an agent's own, is left out too. The model
  still receives all of it. **Only new saves change: threads already saved keep the text**, in
  stored messages with the role `system`. `'client'` mode is unchanged.

## [0.120.0] — 2026-12-23

### Added

- **A mount can word the approval card of the agent's routine tools.** `routine_card_text=` takes a
  function that gets a django-spec-agents `RoutineCard` and returns what the person reads before a
  routine is created, updated or paused. Without it the card has the same text as before, in
  English. A function that raises or returns no text fails the call: nobody is asked and nothing is
  written. It needs `routine_authoring=True`. See
  [Word the approval card](https://artui.github.io/django-ag-ui/routines/#word-the-approval-card).
- **A saved widget's row says whether the viewer may delete it, and why they cannot share it.** Each
  row of `GET widgets/` has `deletable`, the policy's `can_write` answer about the widget as it is,
  and `shareRefused: "frozen_path"` where a frozen path is all that keeps this viewer from sharing a
  live widget. Someone who could not share it anyway is told nothing. Both are hints, and the server
  still checks every request. The list now asks `can_write` about every widget, including one with a
  frozen path or a recipe this release cannot read; where the policy raises `RecipeError` for the
  latter, the row says `deletable: false`. See
  [What a row offers](https://artui.github.io/django-ag-ui/widgets/#what-a-row-offers).
- **A refused share says why in a `reason`.** The `400` of a save or a `PATCH` carries
  django-spec-agents' code beside the message: `frozen_path`, `unavailable_button` or `no_viewer`. A
  refusal without a code has no `reason`. See
  [Sharing](https://artui.github.io/django-ag-ui/widgets/#sharing).

### Changed

- **The `django-spec-agents` floor is 0.61.0**, in the core dependency and in every extra that names
  it (was 0.60.0): it has the `card_text=` of the routine tools and the `code` of an
  `InvalidWidgetError`.

### Fixed

- **A model's answer that a tool hands on with `ctx.enqueue` is stored as the delivery it streamed
  as.** A reloaded thread showed loose messages instead, the answer as the assistant's own and the
  request part as the user's, and the next message from a tab left open dropped the delivery from the
  stored thread. The same happened to a delivery with citations, a failed tool result, or text around
  a file that is not preserved, and one such delivery split every other delivery of its run. The
  streamed activity's entries now carry the same metadata as ordinary messages. Threads already split
  stay as they are. See
  [Conversation persistence](https://artui.github.io/django-ag-ui/concepts/#conversation-persistence).

## [0.119.0] — 2026-12-23

### Changed

- **A mount with `inbound_queue=` refuses an answer to a call that a deleted thread parked**, with a
  `409`, through `resume/<run>/` and the main endpoint alike, and a queued answer whose thread is
  deleted before a worker takes it runs nothing. This holds for a person's own deleted conversation
  too: once a thread is gone, the mount cannot tell it from a child session's. 0.118.0 did this only
  where the routine model names agents. A mount without `inbound_queue=` still runs the answer. See
  [Child sessions](https://artui.github.io/django-ag-ui/detached-runs/#child-sessions).

### Fixed

- **An approved call of a deleted child session no longer runs without its parent's limits.** The
  limits went with the thread, so the rest of the run had every tool of the mount and asked for
  nothing the parent had gated.
- **A run refused because a named agent's thread was deleted as it began saves nothing.** It saved
  the posted message as a new thread with no lineage, whose every later turn was a `409`. The run
  still ends with `RUN_ERROR` and is audited as failed.
- **A run store that fails while a run is going ends the stream with one `RUN_ERROR`.** The response
  used to break off with no end event, and the audit record said the client had disconnected. The
  event has the code `error`, with the store's words only under `INCLUDE_DETAIL`, and the
  `agent.run` record says that the run failed and why. A run whose end was already sent gets no
  second one.
- **A sub-agent's tool call that ends the sub-agent gets a result.** A call that raised, or that a
  person's stop cut short, was left open on the stream, and the chat showed its row as still running
  under a sub-agent that had ended. Before the `SUBAGENT_ERROR`, the stream now has a
  `TOOL_CALL_RESULT` with the `outcome` `failed` or `interrupted`, and the `ag_ui.subagent` step with
  `ok: false`. See
  [Sub-agents](https://artui.github.io/django-ag-ui/subagents/#the-same-tool-calls-also-ride-tagged-tool_call_-events).
- **A child's report that lands as a page's run ends is answered.** A report that arrived after the
  run last read its inbox stayed unread until the user's next message. On a mount whose
  `inbound_queue=` is a `WakingInboundQueue`, a run a page started now wakes its thread for mail
  that arrived during it, as a headless run does, through that queue's `runner` and `timeout`:
  detached or not, a resume, or a run cut short by its client leaving or a person's stop. A run that
  failed does not wake, nor does mail that was already waiting when the run started, nor, after a
  headless run either, a child session's thread deleted during the run. Under WSGI a page's run
  still wakes nothing. See
  [Child sessions](https://artui.github.io/django-ag-ui/detached-runs/#child-sessions).

## [0.118.0] — 2026-12-23

### Added

- **A routine that runs as a named agent works on a mount without `work_items=`.** The mount looks
  an `actor` up in the routine model's `named_agent_model()`, for the firing and for every later
  run of its thread. It needs `inbound_queue=`. On any mount whose routine model names
  agents, an answer to a call that a deleted thread parked is refused with a `409`, and so is a turn
  on the deleted thread of the routine's last firing (`WorkItemThreadError` from the server), since
  either would run as the person alone. See
  [A routine that runs as a named agent](https://artui.github.io/django-ag-ui/routines/#a-routine-that-runs-as-a-named-agent).
- **The routines editor serves standing duties**, routines with an `actor` and no `requester`, to
  their agent's sponsor, or to whom a policy with `decides_standing_duties` admits. Each routine on
  the wire has three more keys: `actor`, `standingDuty`, and `canOpenThread`, false for someone who
  may run a duty and does not own its threads. A duty's threads name it in the thread list.
- **The model is told when a file an earlier run read is no longer attached.** After an approval, an
  answer, a new message or a headless follow-up turn, the history has the note a tool left beside a
  file and not the file. The model now reads "[name] is no longer attached." and how to get the file
  back. The stream, a replay, the stored thread and the snapshot keep the original note, and a
  resume from the snapshot of the run that read the file still sends the file. This comes from
  django-spec-agents 0.60.0's `DetachedFileNotes`: a mount with its own `agent_factory=` adds it to
  its `Agent`. See
  [Bytes reach the model, not the row](https://artui.github.io/django-ag-ui/concepts/#bytes-reach-the-model-not-the-row).
- **The audit record of a run says whom it acted as.** The `agent.run` event of a run that was
  cancelled, stopped, timed out or failed, and the `answers.shared_run` event, now carry
  `impersonated`, the person whose access an impersonated run used, and `chain`, the named agent and
  whom it worked for. Both are `None` for a run as its user. A sink that stores its own columns
  needs one for each. See
  [Whom a record names](https://artui.github.io/django-ag-ui/concepts/#whom-a-record-names).

### Changed

- **The `django-spec-agents` floor is 0.60.0**, in the core dependency and in every extra that names
  it. A routine's `principal` is now its `requester`, so **a project with a routine model owes a
  migration written by hand, and a `can_run` that takes a chain**: see
  [Upgrading from 0.59](https://artui.github.io/django-spec-agents/routines/#upgrading-from-059).
  django-ag-ui 0.117.0 does not work with it: run now, a delete and the thread list of a mount with
  `routine_model=` fail there.
- **A routine `run/` refuses says why.** The `409` carries django-spec-agents' reason, such as a
  disabled agent, in place of one fixed sentence.
- **A mount whose `routine_model=` and `work_items=` name two different models in
  `named_agent_model()` is refused at construction**, since a handle would be looked up in the
  wrong one.

## [0.117.0] — 2026-12-23

### Added

- **A person can mention a named agent, and the run may hand work to it.**
  `agent_mention_source(TeamAgent)` finds the rows of your django-spec-agents `AbstractNamedAgent`
  model that the model's own policy lets the person see and mention. The handles that resolve
  become `ctx.deps.mentioned_agents`, so django-spec-agents' `DelegationToolset` offers
  `delegate_to` for those agents only. They are looked up again on every run, before it begins. See
  [Agents under `@`](docs/mentions.md#agents-under).
- **`AGUIServer(work_items=...)` runs a named agent's threads.** Every run of a thread whose stored
  lineage has a chain, the first included, now acts as that chain, looked up again once the run
  holds the thread; a link that may no longer act ends the run before any model request. A tool
  that reads `ctx.deps.user` has to allow for `None`, which a standing duty has. See
  [Work a named agent does](docs/detached-runs.md#work-a-named-agent-does).
- **`WorkItemThreadError`**, raised by a headless or queued start of a work item's thread that has
  no stored lineage. A browser gets a `409`.

### Changed

- **The `django-spec-agents` floor is 0.59.0**, in the core dependency and in every extra that names
  it, for its named agents, work items and stored chains. See the
  [django-spec-agents 0.59.0 notes](https://github.com/Artui/django-spec-agents/releases/tag/v0.59.0).
- **A mount without `work_items=` refuses a thread whose lineage has a chain**, with
  `ImproperlyConfigured`. It used to run the thread as the person alone.

### Fixed

- **A headless start that names only its routine keeps the thread's stored parent and bounds.** On
  a child session's thread, `routine_id=` with no `parent=` or `lineage=` ran with every tool of
  the mount.
- **A tool call an escaped `CancelledError` interrupts now gets a result.** Since 0.116.0 such a run
  ends with `RUN_ERROR`, but the call itself ended with `TOOL_CALL_END` and nothing after it. It now
  gets a `TOOL_CALL_RESULT` with `outcome: "failed"` ("Tool execution was interrupted by an error.")
  before the `RUN_ERROR`, as does any other call still running; a call already answered keeps its
  result. A disconnect, a person's Cancel, the run timeout and a sub-agent stop end a run as they did.
- **A `CancelledError` a run store lets escape fails the run.** One raised while the run's log was
  written, which nobody had asked for, recorded the run as cancelled and closed the stream as if it
  had finished. The run is now recorded as failed, and the stream raises, as for any other error
  from the store.

### Documentation

- **`PRESERVE_FILE_DATA` no longer says the chat cannot show a model's files.** From
  `agents-web-components` 0.49.0 the chat draws a PNG, JPEG, GIF, WebP or AVIF and offers every
  other type as a download, live and from the stored thread. A page with a Content-Security-Policy
  needs `data:` in its `img-src` to show the picture. See
  [`PRESERVE_FILE_DATA`](docs/configuration.md#preserve_file_data).
- **The memory guide takes its namespace from `memory_namespace_for_run(ctx.deps)`**, which is the
  agent's own in a run as a named agent, and the user's otherwise.

## [0.116.0] — 2026-12-23

### Changed

- **Some modules are now named for what they export.** Every old path still imports, but a test
  that patches a name a module looks up patches the new module: `agent.django_agui_view` (was
  `agent.agui_view`), `agent.agui_headless_runner` (`agent.headless_runner`),
  `agent.start_from_sync` (`agent.queued_start`), `agent.drop_reasoning_events`
  (`agent.reasoning_filter`), `agent.validate_point` (`agent.chart_limits`) and `answers.utils`
  (`answers.shared_run`). `agent.message_model_id`, `agent.prompt_metadata` and
  `agent.message_citations` are split into one module per function.

### Fixed

- **A run whose tool lets a `CancelledError` escape ends, instead of leaving its stream open.** A
  tool that awaited a task something else had cancelled raised `CancelledError`, which nothing
  passed on: the chat waited for ever, Cancel did not end it, and the thread stayed taken. Such a
  run now ends with `RUN_ERROR` (code `error`), is audited as a failed run, and frees its thread,
  with and without a run store. A disconnect, a person's Cancel, the run timeout and a sub-agent
  stop end a run as they did.
- **Stopping a task-controlled sub-agent no longer shows the sub-agents under it as failed.** A
  plain delegation running inside a task a person stops, at any depth, now closes with
  `SUBAGENT_ERROR` and `code: "cancelled"`, as one inside a stopped plain delegation already did.
- **A sub-agent that crashes inside a task-controlled one shows as failed.** pydantic-ai-harness
  hands such a crash to the model as text, so the delegation closed with `SUBAGENT_FINISHED`. It
  now closes with `SUBAGENT_ERROR`, as one that crashes outside a task already did. So does one
  whose failure, other than a timeout or a spent budget, `on_failure` answers, as a
  task-controlled sub-agent's already did.
- **A cleaned file stays away from the model on pydantic-ai 2.82 and later.** From 2.82 a
  file in a history the client posts loses its provider id, so the snapshot of a later run
  held it without one. Resuming or forking that run after `agent_store_strip_inline_bytes
  --include-preserved` no longer matched the file with the thread's cleaned record, and gave
  it to the model again. The record is now matched on the file's other details too. If more
  than one file that lost its id may be the cleaned one, the model is given none of them; a
  file the thread still holds is never left out.
- **A client's system message is still dropped on pydantic-ai 2.84 and later.** With
  `MANAGE_SYSTEM_PROMPT` at its default of `"server"`, 2.84 stopped dropping it and gave its
  text to the model as quoted user-level data. The text no longer reaches the model on any
  version, as the setting documents, and dropping it still raises a `UserWarning`.

### Documentation

- **The sub-agent and code-mode examples run.** They passed a function with no parameter in
  `capabilities=`. pydantic-ai gives such a function the run context, so every run ended with
  `RUN_ERROR`. The examples now pass the capability itself. If you copied one, do the same, or
  give the function a `ctx` parameter.
- **The tool catalog's nested argument keys are documented.** An `arguments` node can carry
  `properties` (an object's fields) and `items` (a list's elements), from django-spec-agents
  0.54.0. No floor changes.
- **The CSRF default is stated for every view that has it.** The connector and widget views check
  CSRF unless `csrf_exempt=True`, as the skill and routine editors do. The docs named only those
  two.

## [0.115.0] — 2026-12-23

### Added

- **A routine or a child session can draw a surface.** `AGUIServer(a2ui_catalog=...)` is the A2UI
  catalog the pages register, or a callable taking the request, for the headless runs no page posts
  one to; `build_ag_ui_config(a2ui_catalog=...)` and `DJANGO_AG_UI["A2UI"]["CATALOG"]` set it too.
  With it a headless run is offered `render_a2ui`, and what it draws names that catalog, so it can
  be saved as a widget and refreshed. A run a page starts still uses only the catalog the page
  posts. The catalog joins each headless run's context, 12,143 characters for the web component's
  basic one. A document no run could use is refused when the endpoint is mounted.
- **A routine can be deleted from the editor.** `DELETE routines/<id>/` removes the caller's own
  routine and answers `204`; the conversations its firings started are kept and name no routine
  from then on. It is a `409` while the last firing is pending or its thread waits on a person, a
  `403` when the policy's `can_write` refuses, and a `404` for any other id. The list now says
  `"canDelete": true`, which makes the web component (0.47.0 and later) offer Delete. See
  [Routines](https://artui.github.io/django-ag-ui/routines/#deleting-a-routine).
- **A routine's runs say when they started.** Each run in `routines/<id>/runs/` carries
  `startedAt`, and the newest `finishedAt`, read from the mount's `step_store`. A time the store
  does not hold is `null`.

### Changed

- **A mount with A2UI enabled and a `run_store=`, but no `a2ui_catalog`, logs a warning once at
  startup**: its headless runs cannot draw. Nothing else changes for it.
- **A run in `routines/<id>/runs/` leaves out what is not known.** An earlier firing has no `runId`
  or `state`, and the newest no `state` when the queue cannot say, where each was `null`: the
  routines contract's schema takes a missing key, not a `null`.

### Fixed

- **The documented model ID is one the Claude API serves.** The README, the docs and the
  missing-model error now use `anthropic:claude-sonnet-5-6`. `anthropic:claude-sonnet-4.6` is
  not an Anthropic ID (theirs is hyphenated) and Pydantic-AI sends it as written;
  `anthropic:claude-sonnet-4-5` names a retired model. The `MODEL_SETTINGS` and
  `FORWARD_REASONING` examples no longer pair the model with a `temperature` or a thinking
  budget, which it does not take.
- **A reattached client sees a call on an earlier message where the live client put it.** When a
  run drew an activity over a message of an earlier turn and a tool call then named that message
  as its parent, most replays put the call back into the message and lost the activity's place.
  Runs that start a call again, answer it before asking or more than once, or draw over the
  message holding it also replay in the live order in many more cases. To keep an answer in its
  place, a replay can now leave a call out of its `MESSAGES_SNAPSHOT` and send it as
  `TOOL_CALL_START`, `TOOL_CALL_ARGS` and `TOOL_CALL_END` right after. A run that starts one call
  id twice and draws an activity over the message holding it can still differ: see
  [Where the messages can differ](https://artui.github.io/django-ag-ui/detached-runs/#where-the-messages-can-differ).
- **A late answer replays next to its call for a client that holds the thread.** When a run
  answered a call of an earlier turn and the thread held a thought after that call, the client put
  the answer below the thought. Such an answer now follows the snapshot as its own
  `TOOL_CALL_RESULT`. Where the stored conversation does not show where it belongs, it can still
  come below: see
  [A client that already holds the run](https://artui.github.io/django-ag-ui/detached-runs/#a-client-that-already-holds-the-run).
- **A replay is no longer refused when an activity was drawn over a subagent's message.** The
  blank that stood in for the message lost its `subagentRunId`, so `@ag-ui/client` refused the
  subagent's open call, or its later text or call, on that message.
- **A replay no longer fails with `KeyError: 'content'`** when a tool call opened a message and
  text then arrived under that message's id.

## [0.114.0] — 2026-12-21

### Added

- **A project says what `@` and `#` find, and the agent is told what a person mentioned.**
  `AGUIServer(mentions=[MentionSource(...)])` serves `mentions/`, the triggers and the search a
  composer reads, under the mount's own policy. Each run resolves the references in
  `metadata.mentions` again as its own user, once per source and at most 20, where a cancel and the
  run timeout reach an async `resolve`, and puts the answers first in the fenced client context, on
  both `RUN_CONTEXT` channels; on the `tool` channel the sources are asked only when the model calls
  `get_client_context`. A reference that does not resolve reads `not found or not permitted`,
  whichever it was, ahead of the browser's own text. On a resume or a fork the stored turns count
  too. `MentionSource`, `MentionMatch` and `MentionRef` are exported. See
  [Mentions](https://artui.github.io/django-ag-ui/mentions/).
- **`mentions_throttle=` limits the searches of `mentions/`**, which a composer sends while a person
  types.
- **The capabilities document names `mentions`, and an agents directory entry carries
  `mentions_url`**, `null` for a mount without sources.
- **A saved widget can be shared later, and taken back.** `PATCH widgets/<id>/` with
  `{"scope": "shared"}` or `{"scope": "personal"}` moves the widget in place, so its id, its saver
  and every pin stay, and answers `200` in the shape of a save's. It is a `400` with `field` `scope`
  for a frozen path, a button that would stop working once shared, or a policy whose `keeps_viewer`
  says nobody would see the widget; a `403` when `can_write` or `allows_shared_snapshot` refuses;
  and a `404` for a widget the caller may not see. Each row of the list has `scopes`, the scopes
  this caller may move that widget to, `[]` where there is none, so the list now asks the policy
  about every widget in it. A shared widget is listed for its viewers, not pinned, and only its
  saver sees the saved values of a live one. See
  [Sharing](https://artui.github.io/django-ag-ui/widgets/#sharing).
- **A person can stop one running delegation, and the run goes on.** With a run store,
  `POST threads/<id>/delegations/<delegation_id>/stop/` (`thread_delegation_stop`) stops any
  delegation a `SubAgentObserver` reports, task-controlled or not, except a task on a remote worker,
  which answers `409` `remote`. The delegation closes with `SUBAGENT_ERROR` `code: "cancelled"`, and
  so does any plain delegation it started; delegations beside it keep their results, and the parent
  model is told: "A person stopped the sub-agent '<agent>' before it finished; there is no result.
  Do not delegate this task again unless the person asks." Two new `ag_ui.subagent` steps say what
  can be stopped: `stoppable` after the open, and `stop_requested` (`source: "user"`) on the first
  accepted stop. `stoppable` is left out of a stream or page read through a process that cannot stop
  the run, as for a run in a queue worker. Refusals add the reasons `no_delegation` (`404`) and
  `stopping` (`409`). There is nothing to configure. See
  [Stopping a delegation](https://artui.github.io/django-ag-ui/subagents/#stopping-a-delegation).

### Changed

- **A task a person stops gives its parent the same words.** After
  `threads/<id>/tasks/<task_id>/cancel/`, forced or not, the parent of a cancelled task reads that a
  person stopped it, in the foreground result and in a background task's report, instead of the
  harness's "Task stopped; no successful result is available." A forced `cancel/` also sends the
  `stop_requested` step.

### Fixed

- **A sub-agent step no longer arrives after its delegation's close.** When the client was slow to
  read, a step taken from the queue could be sent after the events queued behind it.

## [0.113.1] — 2026-12-17

### Changed

- **django-spec-agents 0.52.0 is the floor** (was 0.51.0), for the widget file references and the
  write callbacks below. See the
  [django-spec-agents 0.52.0 notes](https://github.com/Artui/django-spec-agents/releases/tag/v0.52.0).
- **Skill and routine events come from this package's authoring tools, not from the save.** The
  mount no longer listens for skill and routine saves. `ag_ui.skills_changed` is sent when the
  authoring tools (`skill_authoring=True`) create, update, disable or enable a stored skill, and the
  `routines` / `routines/<id>` invalidation (reason `routine_saved`) when the routine tools
  (`routine_authoring=True`) make an approved create, update or pause. Each is queued through
  django-spec-agents' `on_write` and streams once the write commits, as before; a refused write
  still sends nothing. A host's own code that saves a skill or routine during a run no longer sends
  the event by itself, and a mount with `skill_policy=` or `routine_model=` but without the
  matching authoring setting sends neither. A host tool that writes a routine sends the same
  invalidation with `transaction.on_commit(lambda: publish_invalidation(ROUTINES_KEY, key,
  reason="routine_saved"))` from the thread that writes, and one that saves a skill calls
  `announce_skill_changed(skill)`, below. The skill and routine editors' own writes
  never sent an event, since they do not run inside a run, and still send none. See
  [User skills](https://artui.github.io/django-ag-ui/user-skills/) and
  [Routines](https://artui.github.io/django-ag-ui/routines/).
- **A host's tool announces a skill it saves, with `announce_skill_changed`.** A host tool that
  saves a skill row during a run calls `django_ag_ui.skills.announce_skill_changed(skill)` inside
  the write's transaction, and `ag_ui.skills_changed` streams once the write commits, and not at
  all if it rolls back. Outside a run the call does nothing. The authoring tools announce through
  it too. See [User skills](https://artui.github.io/django-ag-ui/user-skills/).
- **A host's tool announces a connector it writes, with `announce_connector_changed`.** The
  mount no longer listens for connector saves and deletes, so a save during a run no longer
  sends `ag_ui.connectors_changed` by itself. No tool of this package writes a connector, so
  only a host's own tool loses the event: it now calls
  `django_ag_ui.connectors.announce_connector_changed(connector)` inside the write's
  transaction, before a delete, and the event streams once the write commits, as before.
  Outside a run the call does nothing. See
  [Connectors](https://artui.github.io/django-ag-ui/connectors/).

### Fixed

- **A saved widget keeps the files it shows.** A widget that showed an upload by its
  `attachments/<id>/` address lost the image once the last conversation quoting that file was
  deleted. With django-spec-agents' `DefaultAttachmentStore` as `attachment_store=`, a save now
  records those files as ones the widget uses, in the same transaction, and `DELETE widgets/<id>/`
  releases them in the same transaction as the delete, so a file goes only once neither a
  conversation nor a widget uses it. Another attachment store behaves as before. Needs
  django-spec-agents 0.52.0, now the floor. See
  [Widgets](https://artui.github.io/django-ag-ui/widgets/#after-the-conversation-is-deleted).
- **A reattached client holds the run's messages in the order it saw them live.** Seven cases went
  wrong, though no content was lost. A chart the client saw live, replayed from before it with no
  row saved, jumped above the text before it. A host tool's activity first drawn with `replace:
  false` had its patches applied twice. A late tool result could sit past a thought instead of after
  its call, and a result to a call nothing holds could sit past the answers before it. A result to a
  call whose message the run then drew an activity over could sit past a thought, and a replay
  opened while that call was still open showed it again in a message of its own; the snapshot leaves
  such a call out of its message, and the replay reopens an open one in it and draws the activity
  again. A call the run then drew an activity over showed again in a message of its own when it had
  no parent message, or when the run merged into that activity with `replace: false`. A replay's
  snapshot now also stands in for the run's messages up to the last activity the log draws after
  `after`, as it already did up to the next thought, each where a client that stayed connected has
  it, and holds a tool result only where its own event would put it elsewhere. No activity is
  declared gone that 0.113.0 kept. The last reply of a reattach and its event ids do not change.
  Three cases remain, listed on the page: two kinds of activity the stored conversation leaves out,
  and several answers to one call of an earlier turn. See [Detached and headless
  runs](https://artui.github.io/django-ag-ui/detached-runs/#a-client-that-already-holds-the-run).
- **`capabilities/` declares `humanInTheLoop` for a mount with `connectors=`.** A connector's tools
  ask on every call whatever `TOOL_GUARD` says (django-spec-agents' `ConnectorToolset` raises
  `ApprovalRequired`), but `AGUIServer.agent_capabilities()` declared approvals only for an enabled
  guard with no `agent_factory=`, or for `routine_authoring=True`. A mount with `connectors=` now
  declares `supported`, `approvals` and `interrupts`, with or without an `agent_factory=`. A mount
  with neither is unchanged. The `humanInTheLoop` row of the agents directory page names
  connectors.

### Documentation

- **A saved widget outlives its conversation, and the docs say so.** Deleting the conversation a
  widget was saved from leaves it listed and openable, a live one still refreshes, and its buttons
  still ask for consent and run; saving from that chat again is a `404`. Only deleting the widget,
  or a cascade from a foreign key of the host's own widget model, removes it. See
  [Widgets](https://artui.github.io/django-ag-ui/widgets/#after-the-conversation-is-deleted).

## [0.113.0] — 2026-12-16

### Added

- **One setting lets the agent write its user's routines.**
  `AGUIServer(routine_model=..., routine_authoring=True)` offers the agent django-spec-agents'
  `list_routines`, `create_routine`, `update_routine` and `pause_routine`, built for each run's own
  user with the mount's `id` and tool guard, so a project no longer writes a per-run wrapper. Each
  write waits for the person's approval, whether or not `TOOL_GUARD` is enabled, and `capabilities/`
  declares `humanInTheLoop`. Only a run a person started is offered the tools: a routine's firing,
  any other headless run and a child session's thread never are. A fork of a child session's thread
  is the person's own thread, and is offered them. It is off by default. The setting is refused at
  startup without `routine_model=`, or on a mount that already has a tool of one of those names, so
  drop your own wrapper when you turn it on. A `deps_factory=` must keep the request in
  `call_context["request"]`. See
  [Routines](https://artui.github.io/django-ag-ui/routines/#let-the-agent-write-routines).
- **The agents directory says where each agent's saved widgets are.** Each entry of `agents/` has a
  `widgets_url`: the URL of that agent's `widgets/` route when its server was built with `widgets=`,
  and `null` when it was not. With `agents-web-components` 0.46.0 or later the chat takes its widgets
  URL from the entry of the agent in front, so a page with an agents home does not set it. If your
  page sets `data-widgets-url` itself, `null` now removes it for an agent without `widgets=`. An
  older web component ignores the key.

### Changed

- **The `django-spec-agents` floor is 0.51.0**, in the core dependency and in the `[mcp]`, `[specs]`
  and `[connectors]` extras. What a host gets with it, with no change of its own:
  - The thread of a child session or of a routine is titled from its first user message. It was
    called `New conversation` for good. A thread stuck with that name is titled at its next save.
  - A preview is the latest text the user or the assistant wrote. A thread that ended in a tool call
    could show the tool's raw data.
  - `DjangoSessionConversationStore` keeps a rename. The next save used to drop it.
  - A thread that starts with one command and nothing else, such as `/weekly-recap`, is titled
    `Weekly recap`. `DefaultConversationStore` keeps the titles it has stored, but
    `DjangoSessionConversationStore` works titles out when it lists, so there an existing thread
    changes too.
  - A tool may list new arguments: `raw_values`, where a formatter of its spec allows raw values,
    and the arguments of the view context a spec declares. A spec that declares neither keeps its
    schema.

  The `[specs]` and `[mcp]` extras now need `django-service-specs` 0.45.0, and `[mcp]` needs
  `django-spec-mcp` 0.22.0. Read their changelogs before you upgrade, along with the
  [django-spec-agents 0.51.0 notes](https://github.com/Artui/django-spec-agents/releases/tag/v0.51.0).

### Fixed

- **A reattach before the conversation is first saved no longer doubles the reasoning.** A client
  that saw a run's reasoning live, and then read `threads/<id>/events/` from before it, showed that
  reasoning twice while the stored conversation did not hold it, as after a lost connection or a
  Stop in the first turn of a chat. When the run reasons after `after` and the opening snapshot has
  no reasoning, the snapshot now holds the run's messages up to its next reasoning message, blank,
  and the events that follow fill them. So a replay from the start of a first turn that reasons
  opens with blank messages, for a client that held nothing too. No event is skipped.
- **A forked conversation shows the surfaces drawn before the fork, and they can be saved there.**
  With `thread_activity_source=DrawnSurfaces(step_store)`, reloading a thread opened by
  `POST fork/<run>/` returned only what its own runs drew, and saving an earlier surface as a widget
  answered `404`. Both now go on to the thread it was forked from, up to the forked run, and so on
  back through a fork of a fork. Only the caller's own runs are read. A surface whose turn the fork
  edited away is not shown. Deleting the forked run or the fork's own first run from the step store
  loses the surfaces drawn before the fork, and so does a `ProcessHistory` that drops the call from
  the model's history. A forked thread costs more step store reads: at most two for each earlier run
  it goes through, plus one `get_run` and one `list_runs` for each thread it goes back through. The
  number does not grow with the tool calls. A custom step store needs no change.
- **A resumed or forked run tells the agent about files attached before it.** The list of attached
  files was made from the messages the client posted, and a resume or a fork needs only the new turn,
  so the agent was not told of a file attached earlier in the conversation. The list now also reads
  the stored thread as the run resumes it. A file on a turn that the resume cuts, or that an edit
  removed, is not brought in from the thread. Nothing changes for a mount with no conversation
  store, where the list still comes from the posted messages.
- **Going back to a turn the thread had cut keeps what its message carried.** Resuming an earlier run
  cuts the later turns from the thread. Resuming or forking a run of such a turn brought its message
  back without its `metadata`, so its attached files disappeared. The step store's snapshot now
  holds a copy, in pydantic-ai's `ModelRequest.metadata`, which is never sent to the model. A run
  recorded before this release has no copy, and of several user messages posted in one turn only the
  last gets its `metadata` back.
- **An agent with no `name=` or `description=` no longer lists `null` for them in the agents
  directory.** The published contract says both are strings. Such an agent is now listed by its `id`,
  with an empty description.
- **A `deps_factory` that reads `request.body` works in a headless run.** It worked in the browser
  and raised an `AttributeError` on a worker, where it showed only as a failed run. The request of a
  headless run now has an empty body: `body` and `read()` give `b""`, and `POST` and `FILES` are
  empty. An empty body still fails `json.loads`, so a factory that parses it must check first.
- **A store or a skill policy behind a forwarding proxy keeps its optional features.** Since Python
  3.12 one that forwards through `__getattr__` lost them with no error: the mount could not unlink a
  thread, the events view polled the run store instead of waiting on it, a claim did not say which
  parked run it resumes, so a run could be resumed twice, a claim given back was stored as a failed
  run instead of being released, and the policy's reserved names were not applied. Each method is
  now read from the object itself. A store without the method behaves as before, and so does one that
  sets it to `None`.

## [0.112.0] — 2026-12-15

### Added

- **A file the model makes can reach the chat and the stored thread.** Set
  `DJANGO_AG_UI["PRESERVE_FILE_DATA"]` to `True`, or pass
  `build_ag_ui_config(preserve_file_data=True)`, and each such file, for example an image, is
  streamed as a `pydantic_ai_file` activity and stored under the same id. It is off by default, when
  the file reaches neither. Two things to know before you turn it on. `agents-web-components` does
  not draw such a file yet, so only a client that reads the activity shows it. And each file is kept
  as base64 in the thread's row, which makes large rows and large thread loads, and the model is
  sent its earlier files again on each later turn. See
  [`PRESERVE_FILE_DATA`](docs/configuration.md#preserve_file_data).
- **`STORE_FILE_DATA` chooses whether the thread keeps those files.** It is on by default. Set it to
  `False` to stream a file and take its activity out of the thread when the thread is saved; the
  rest of the thread is unchanged. Turning it off also cleans an older thread the next time that
  thread is saved. A run store's log keeps the bytes until it is pruned, and a step store's
  snapshots keep them.
- **Files already stored can be cleaned from every thread.** Run
  `manage.py agent_store_strip_inline_bytes --include-preserved`, which django-spec-agents ships
  since 0.50.0. A cleaned thread still resumes, forks and replays. While the thread holds the cleaned
  file's record, the model is not given the file again, and a client that still holds the original
  cannot put it back. The command does not clean a step store's snapshots, so a run whose turn was
  since edited out of the thread brings its file back when you resume or fork it.
- **`DrawnSurfaces` brings the surfaces the agent drew back after a reload.** With a
  `conversation_store=`, a reloaded chat lost them, so they could not be saved as widgets.
  `AGUIServer(step_store=steps, thread_activity_source=DrawnSurfaces(steps))` puts each one back
  after the tool message that drew it, from the person's own stored runs, with at most two step store
  reads for each run. Nothing changes for a project that does not pass it. See
  [Saving after a reload](docs/widgets.md#saving-after-a-reload).

### Changed

- **`POST fork/<run>/` refuses a thread the server already stores for that person, with a `409`.**
  The forked run's own thread counts. Such a fork used to replace the stored thread and drop every
  turn after that run. The body is `{"error", "run_id", "thread_id"}`, `run_id` being the run you
  asked to fork. Of two forks posted at once into one new thread, one runs: the other gets this
  `409`, or the busy `409` naming the run that holds the thread. That needs a `run_store` and a
  signed-in caller. `resume/<run>/` is unchanged. **A client of your own has to post each fork with
  a new `threadId`.** With agents-web-components 0.42.0 or later there is nothing to do. Version
  0.41.0 and earlier, and every ag-ui-web-component release, fork into the thread on screen: that
  fork is now refused and the thread is kept, so upgrade the chat.
- **A file activity a client posts is dropped, whatever the settings.** The server takes every
  `pydantic_ai_file` and `pydantic_ai_uploaded_file` activity out of the posted messages, and out of
  a posted queued delivery, and puts back the ones its own stored thread holds. So a client cannot
  put a file into the model's history. Before this, a posted one was stored in the thread as the
  client sent it, though the model was never given it. A client that does not post such activities
  sees no change.
  This check is in `DjangoAGUIView`: if you build an `AgentSession` yourself from a client's
  messages, take both activity types out first. An activity an older release stored this way is
  trusted once you turn `PRESERVE_FILE_DATA` on, within that person's own thread.
- **The floor on `django-spec-agents` is now `>=0.50.1`, and a saved widget follows the rules your
  capabilities add.** If you pass `AGUIServer` a capability that wraps the agent's toolset
  (`get_wrapper_toolset`), a refresh, a click and a save now go through it. A tool it hides, with
  `filtered(...)` for example, or holds with `approval_required()`, used to refresh from a widget and
  now answers `refused`. So does every tool hidden by a code mode of your own. A filter that leaves
  the tool visible, and `ToolSearch`, change nothing, and neither does a project with no such
  capability. django-spec-agents 0.50.0 alone already does this, without this release.
- **A denied widget read leaves a log line.** When your widget policy raises `PermissionDenied`,
  `read_widget` still answers as it does for a missing widget, and now logs one warning with the
  person and the widget id, never its title, its data or the exception's words.
- **`read_widget` says a refresh may still be running.** The tool's description and the widgets page
  now tell the model that `unread` or `saved` can mean the page's own refresh has not finished, and
  to read again.
- **Saving a widget finds the run that drew a surface from the run's step events** (`list_events`),
  not from its tool effects. A custom step store must return its events, as the protocol asks. Where
  one run drew a surface twice under one call id, the last is saved.

### Fixed

- **A replay shows a run's reasoning once to a client that already holds the run.** With a
  conversation store, a client that had loaded a finished run's stored messages and then read
  `threads/<id>/events/` from before the run's reasoning showed that reasoning twice, whether the
  model or a host tool sent it. The opening `MESSAGES_SNAPSHOT` now also holds the run's messages up
  to its next reasoning message, blank, and the events that follow fill them. A stored activity had
  a like fault and could end up out of its place: the snapshot's `metadata` now names the stored
  activity types under `@ag-ui/client`, so the client drops its copies and the run draws them again.
  No event is skipped, and a client that starts empty ends with the same messages as before. Checked
  against `@ag-ui/client` 1.0.4 and 1.0.5.
- **A stored activity stays in the thread when reasoning is not forwarded.** With
  `FORWARD_REASONING` off, the stored thread holds reasoning the chat never received. If the chat
  left out the thread's activities on its next turn, the save then dropped every activity after that
  reasoning, such as a chart.
- **An activity from a `thread_activity_source=` replaces the copy the stored thread holds under the
  same id**, in place. Once the chat had posted the activity back with a later turn, a reload
  returned it twice.

## [0.111.0] — 2026-12-15

### Added

- **`WidgetMount(call_limit=)` sets how many different tool calls a live widget may read.** The
  default stays 8 and the ceiling is 50; a limit outside 1 to 50 is refused when the mount is built.
  Raise it where a larger widget is saved with frozen paths. It costs time: the calls run one after
  another on every refresh, for each viewer. A widget saved under a higher limit still refreshes
  after you lower it.
- **`WidgetMount(one_click=)` names the buttons that run on the click alone.** Each name must be in
  `actions=`, or the mount is refused when it is built. Every other button still asks, and so does a
  named one on a widget that holds another binding for it, such as one a model proposed earlier. It
  covers a connector's tool too, even where the viewer never chose "always allow". What you give up:
  nobody sees the arguments first, and a tool that `TOOL_GUARD` holds for approval runs without one.
  Send the amount or version the person saw and have the tool refuse when it has changed. A repeated
  post runs the tool twice.
- **A save sent twice makes one widget.** A save may carry a `saveKey`, made once by the page. A
  repeat with the same body answers `200` with the first widget and does not count against the
  mount's `throttle`. One with another body is a `409` with `"reason": "body_changed"`, and one sent
  while the first still runs a `409` with `"reason": "still_saving"`. The key belongs to the
  signed-in person at that URL and is kept for 24 hours. There is no model and no migration. Keys are
  in Django's `default` cache, so serve widgets with a cache your processes share, such as Redis or
  Memcached: a key that is evicted loses the protection.
- **`SENT_BY_TOOL_FIELD` (`sent_by_tool`) marks a message a host tool sent itself.** It is a
  `metadata` key set to `true`, beside the tool's own metadata, on the stream and in the stored
  thread. A frontend can read it to draw such a message its own way. It lives in
  `django_ag_ui.constants`. A client can set it too, so it is no proof of who wrote a message.
- **The agent can read the saved widget a person asks the chat about.** agents-web-components 0.44.0
  lets a person ask about a saved widget, and sends only which widget it is. A mount with `widgets=`
  now offers such a run a tool, `read_widget`, which takes no arguments and reads that one widget as
  the person may see it. It asks your widget policy on every call. It never gives the recipe or what
  a button calls, and gives the saver's values at bound paths to the saver only. For a live widget it
  reads the person's own values, and shares one refresh an interval with the page. The server needs
  nothing. In the page, set `chat-about` and hand the event's `detail` to `chatAbout()`. To ask the
  person before each reading, name `read_widget` in `TOOL_GUARD["REQUIRE_APPROVAL"]`. A tool of yours
  or of the page that is already called `read_widget` stays, and this one is then not offered. Rename
  yours if a capability brings it or it is inside a toolset you wrap, or a run about a widget ends
  with an error. See
  [Asking the chat about a widget](https://artui.github.io/django-ag-ui/widgets/#asking-the-chat-about-a-widget).

### Changed

- **django-spec-agents 0.49.0 is now the lowest version, in the core and in `[specs]`, `[mcp]` and
  `[connectors]`.** `[mcp]` therefore needs django-spec-mcp 0.20.0. If you run several processes,
  upgrade them all before you raise the call limit of a live widget: an older one cannot read a
  recipe of more than 8 calls.
- **A saved widget now runs two hooks of the agent's capabilities**, `prepare_tools` and
  `before_tool_execute`, on a refresh, a click and a save. You have nothing to switch on: it comes
  with django-spec-agents 0.49.0. A tool that a capability hides or stops on a run is now refused
  here too, and a save does not bind it. **With `TOOL_GUARD` on, a tool it holds for approval no
  longer refreshes**, even where `read_only_tools` names it; a click a person agreed to still runs.
  A capability with a model of its own asks it on every refresh. See
  [The hooks of a capability](https://artui.github.io/django-spec-agents/widgets/#the-hooks-of-a-capability).
- **The `[harness]` and `[code-mode]` extras need `pydantic-ai-harness` 0.81, which needs
  `pydantic-ai-slim` 2.81.** Without either extra the package still runs on
  `pydantic-ai-slim` 2.69.
- **A project that compacts has to change its compaction settings.** From harness 0.81 a strategy
  decides what to keep, and pydantic-ai's `CompactionThreshold` decides when. `max_messages`,
  `max_tokens` and `max_fraction` on a strategy raise a `TypeError` when the server is built, and
  `CompactOnRequest` no longer takes a strategy. Before:

  ```python
  capabilities = [
      CompactionObserver(SlidingWindowCompaction(max_messages=80, keep_messages=40)),
  ]
  # or, when the model asks:
  capabilities = [
      CompactionObserver(
          CompactOnRequest(SummarizingCompaction(model="...", max_messages=1), max_per_run=2)
      ),
  ]
  ```

  After:

  ```python
  from pydantic_ai.capabilities import CompactionThreshold

  capabilities = [
      CompactionThreshold(tokens=100_000),
      CompactionObserver(SlidingWindowCompaction(keep_messages=40)),
  ]
  # or, when the model asks:
  capabilities = [
      CompactionObserver(SummarizingCompaction(model="...")),
      CompactOnRequest(max_per_run=2),
  ]
  ```

  No threshold counts messages: turn a `max_messages` into `tokens`, or into a `fraction` of the
  model's context window. Keep `CompactionObserver` around the strategy, not around
  `CompactionThreshold` or `CompactOnRequest`, which only ask. See
  [Compaction](https://artui.github.io/django-ag-ui/compaction/).
- **The sizes in a compaction event count the conversation only.** Harness 0.81's sliding window
  leaves a note where the messages were. `before`, `after` and `removed` do not count that note, a
  summary, a message that holds only the system prompt, or pydantic-ai's record of a loaded
  capability. With a summarizing strategy the numbers can differ by one from before. The event's
  shape is the same.
- **The model no longer reads a message a host tool sent itself.** A client posts the thread back
  with that message in it, and the next run gave it to the model as something the model had said.
  Every later run now leaves it out: a posted turn, a resume, a fork, and a queued, detached or
  headless start. A host that relied on the model reading those words must put them in the tool's
  return value. A thread with no conversation store depends on the client to post the message's
  `metadata` back, as `@ag-ui/client` 1.0 does.

### Fixed

- **The chat shows a compaction again with harness 0.81.** It compacts in pydantic-ai's
  `compact_history` hook, which `CompactionObserver` did not measure, so a project was compacted
  with no event. The observer now measures that hook, and still measures
  `before_model_request`, where a capability of your own may trim the history. A request the
  provider refuses as too long is compacted again, and reports one compaction.
- **A guide the model loaded stays offered after a compaction drops its load.** pydantic-ai records
  the load again after the compaction, and a resumed run did not read that record. On a route the
  guide does not name, the run left it out and told the model its text was withdrawn.
- **The tools endpoint shows the MCP server's tools as the caller may see them.** It asks the server
  for the user the request was authorized as: the one `get_user` returned, else `request.user`, else
  an `AnonymousUser` for a visitor who is not logged in. A tool the server's `tool_gate` hides from
  that caller is left out, and one they may see is kept. A server with a `tool_gate`,
  `FILTER_LISTINGS_BY_PERMISSIONS` or `PER_CALLER_TOOL_SCHEMAS` raised `ValueError` on `GET tools/`
  before; it now answers. Nothing to do: a server with none of the three lists the same tools for
  everyone, as before.
- **A message a host tool sends itself is stored.** A tool can send a text or reasoning message by
  putting AG-UI events in `ToolReturn.metadata`. It was shown live and gone after a reload. The
  thread now keeps it after the tool's result, under its own id and with its metadata, role and name,
  when the run completes, fails or is cancelled, and a resume or a fork keeps it. Nothing needs
  switching on. Give each message a fresh id, and send it as start, content and end events: one
  sent as chunk events is still not stored.
- **The replies around such a message keep the ids they streamed with.** After a text message the
  run's text-only replies were stored under new ids, and after a reasoning message its thoughts
  were, so a rating or any other state kept by message id was lost. A client that opened the events
  route after the run held the final reply twice, once under each id.
- **A replay keeps the `name` of a text message.** A client that joined once a named message had
  started had it without its name.

### Documentation

- **The README opens with what the package does and a recording of it.** The feature list follows the quick start.

## [0.110.0] — 2026-12-15

### Changed

- **The `RUN_STARTED` that opens an event-stream replay carries no `input`.** The
  `MESSAGES_SNAPSHOT` right after it holds the run's new turn. Read the turn there, or from the
  events route's JSON page, whose `RUN_STARTED` is unchanged.

### Fixed

- **A client that joins a thread's later run with no messages shows them in the stored order.** The
  events route repeated the run's new prompt in its `RUN_STARTED`, so such a client put that prompt
  above the earlier history. A client that had already loaded the thread was not affected.
- **A replay keeps the opaque values a run sent.** A client that joined after a signed thought, a
  failed or denied tool call, or a call of one of pydantic-ai's own tool kinds had those messages
  without their `encryptedValue`, so what it posted next had lost the thought's signature or the
  call's outcome.
- **A replay keeps the metadata a host tool put on a message.** A host tool can send a text or
  reasoning message of its own, with `metadata` on its start or, for a reasoning message, its end.
  A client that joined once the message was past had it without that metadata.
- **A file a tool queues with `ctx.enqueue` is no longer left in the stored thread.** Its base64
  stayed in the row, inside the `pydantic_ai_enqueued_messages` activity the delivery is stored
  as, and went to the browser on every thread load. The bytes are now taken off that activity as
  off a user message: text and files given by URL stay, and a delivered message that was only a
  file is dropped, with the activity if it held nothing else. A file a host tool returns as its own
  value still stays in its tool result, and a run store's log keeps the activity as it streamed
  until the log is pruned, so a replay matches what the live client got. Rows already stored keep
  their bytes: `agent_store_strip_inline_bytes` does not look inside an activity.

## [0.109.0] — 2026-12-14

### Changed

- **The `django-spec-agents` floor is 0.48.0**, in the core dependency and in the `[mcp]`, `[specs]`
  and `[connectors]` extras.

### Fixed

- **A client that joins a run late gets the charts and surfaces drawn before it joined.** The events
  route opens with the run's messages, and left its activities out. A new client showed none of
  them until the thread was loaded again, and one that reconnected could lose the one it held when
  the thread had another. The opening messages now hold each activity as the live client does,
  updates included.
- **Resuming a run whose prompt held an inline image keeps the image in the stored thread.** After
  an earlier run was forked in the same thread, a resume lost the image, and where two replies had
  the same text it brought the forked turn back. The client's image bytes are now written back to
  the stored thread on a resume or a fork. Each run records a digest of the inline files its client
  sent, in the step store's snapshot, and of the files in user messages only those are kept: one
  the server loaded, such as a `read_attachment` result, is still left out. A file a tool returns
  stays in its tool result. Runs recorded before this release have no digests, so their images
  are still lost. `docs/concepts.md` lists the other limits.
- **The audit line says why a widget could not reach a capability given as a function.** Only a run
  may call such a function, so a refresh or a click that needs its tool is `unavailable`, as before.
  The line used to say that the toolset no longer offered the tool.

## [0.108.0] — 2026-12-14

### Fixed

- **Two replies with the same text no longer cost a stored thread one of its turns.** Resuming a
  run after its thread had branched, or forking it into a new thread, could match a reply to
  another turn's reply by its text alone ("Done.", a canned refusal). The stored thread then
  lost the real prompt, or showed one the run never saw. A reply now takes no stored id when its
  own prompt is missing from the stored thread. What the model was sent was always right.
- **A chat that reconnects mid-run keeps which model wrote each message.** A client that opened
  the events route partway through a run, or came back to it, was handed the earlier messages
  without the `model_id` (and the `model_fallback` mark when a fallback answered), the citations
  and a tool result's `outcome` or `answered_by` that the live stream had put on them, so a model
  badge or a citation vanished on a replay. The same held for the `connector` stamp on a tool
  call. The replay now sends each message and tool call with the metadata its events carried.
- **Saving a surface drawn in A2UI v0.9 is a `400` that says why.** A catalog that declares no
  `protocolVersion`, or `v0.9`, draws v0.9 operations, and `POST widgets/` kept them with a `201`
  although a widget holds A2UI 1.0 only, so the element it wrote might not draw it. The refusal
  names no `field`, comes before the throttle, the model and the policy, and stores nothing,
  for a live save and a snapshot alike.
- **A caller who may not write is offered no save mode, and a live save of theirs is a `403` at
  once.** The list's `modes` asked the policy only `allows_shared_snapshot`, and a live save asked
  `can_write` after the recipe was written, so a refused caller was offered modes and then paid a
  model call and a throttle place for a `403`. Both now ask `can_write` of a widget not saved
  yet, and `modes` holds empty lists where it refuses every one. **If your `can_write` reads what
  a widget holds, check it:** for `modes` it sees only the scope, the mode and `saved_by`, with no
  title, no catalog and `[]` for operations. For the early answer to a live save it sees those,
  the title, the operations and the catalog. Neither has a recipe or actions, so `get_recipe()`
  is `None` there, for a live widget too.

### Changed

- **Fetching one saved widget loads one widget.** The route loaded every widget the policy's
  `visible` returned, surface and all, to find one id. Where `visible` is a queryset it now reads
  only the primary keys, then loads the one asked for; a list, or a queryset that takes no
  `filter()` (sliced, combined), is still walked.

## [0.107.0] — 2026-12-14

### Added

- **`AGUIServer(widgets=WidgetMount(...))` serves saved widgets.** A widget is an A2UI surface the
  agent drew, kept outside the chat. `widgets/` saves one from the caller's own stored run and
  lists those the caller may see, `widgets/<id>/` fetches or deletes one, `.../refresh/` reads its
  data again as the viewer with no model in the loop, `.../actions/` takes a click on one of its
  buttons, and `.../pin/` keeps each viewer's own pins.
  A `live` widget keeps the recipe that computes its data, written at the save by the model
  `DJANGO_AG_UI["WIDGET_COMPILER_MODEL"]` names (by default, the one the caller's runs use). A
  `snapshot` keeps the data as it was saved and is never refreshed; a shared one is refused unless
  your policy allows it. The mount needs `step_store=`, your widget and pin models, and a cache
  its processes share. `capabilities/` lists the surface as `widgets`. See the new Saved widgets
  page.
- **A saved widget's button can call a tool, once the viewer agrees to the exact call.** No button
  does anything until you opt in: `WidgetMount(action_tools=[...])` names the writing tools a model
  may bind buttons to when a widget is saved live, and `WidgetMount(actions={...})` binds them
  yourself. A click answers `consent` with the tool and its arguments, and runs when it is sent
  again with the card's token. A model can propose the wrong tool from your list, so name only
  tools you would accept on any button. A host whose widget model was made on django-spec-agents
  0.46 needs a migration for the new `actions` column: run `makemigrations` and `migrate`.

### Changed

- **The `django-spec-agents` floor is 0.47.0**, in the core dependency and in the `[mcp]`,
  `[specs]` and `[connectors]` extras. If you use its `contrib.store` and come from a release
  before 0.46.0, **stop every process on the old version before you run `migrate`**: it moves each
  stored message to a row of its own and drops `StoredConversation.messages`. `DefaultStepStore`
  now keeps only a run's newest snapshot, so if you read `StoredSnapshot` rows as a history, copy
  them before you upgrade: the older ones are gone once their run saves again. See
  [Upgrading to 0.46](https://artui.github.io/django-spec-agents/storage/#upgrading-to-046).

### Documentation

- **The README and the guides name `@artooi/agents-web-components`, the web component that replaced
  `@artooi/ag-ui-web-component`.** The old package is archived. Its version floors are gone from
  the approval and charts guides, since every release of the new one has both.

## [0.106.0] — 2026-12-13

### Added

- **The capabilities document states the mount's client-context ceiling, as `maxContextChars`.**
  The value is `RUN_CONTEXT["MAX_CHARS"]` (20,000 by default): the most characters of `context`
  entry values the model is shown in one run. With it, `@artooi/agents-web-components` 0.41.0 or
  later warns in the browser console when the A2UI catalog a page posts is longer, on a chat
  with `data-capabilities-url`. The key is left out when `CLIENT_CONTEXT` is off or `MAX_CHARS`
  is below 1, and a subclass's `agent_capabilities()` cannot set it: one it declares is dropped
  from the `agents/` directory entry too. `contractVersion` stays 1, and there is nothing to opt
  into on the server.

### Documentation

- **The A2UI page no longer says the web component's catalog is cut under the default
  `MAX_CHARS`.** It gave the size of a2ui.org's own basic catalog, about 23,600 characters. The
  one `@artooi/agents-web-components` posts is 12,143, so it fits; the page now says what does go
  over, and how to notice.

## [0.105.0] — 2026-12-11

### Changed

- **An `AnswersServer` run no longer parks on a deferred tool call.** A skill whose tool
  raises `CallDeferred`, or whose tool is external, left the run waiting for a result no
  reader could give: the thread ended waiting, the subject answered 404 until a regenerate,
  and a regenerate that parked left nothing served. Now the call returns a refusal ("An
  answer run cannot wait for a deferred result, so this call did not run."), the model
  answers without it, and the answer is stored with `degraded: true`, per-principal and
  shared alike. After a regenerate whose call defers, the regenerate's own degraded answer
  is served, as after any regenerate that completes with a failed call.

## [0.104.0] — 2026-12-11

### Fixed

- **A store-backed run under ASGI works behind a sync-only middleware.** With any middleware
  that is not async capable installed, a run on a mount with a `run_store` failed with
  `CurrentThreadExecutor already quit or is broken` right after `RUN_STARTED`, and the model
  was never called. Chat runs, answers runs, detached runs and a fire-and-forget
  `AGUIHeadlessRunner.start` (no queue) from an async view now run to their end once the
  view has returned.
- **A run's stream closed from another task no longer raises `ValueError` from the
  compaction and invalidation stages**, as the sub-agent stage already did not. A consumer
  that stopped a run early left the compaction stage to the event loop's async-generator
  finalizer, which logged "was created in a different Context" as a task exception, and
  the error replaced whatever was propagating through the close.
- **On an `AnswersServer`, a regenerate that does not complete keeps the previous answer.**
  The stored answer was deleted before every regenerate, and a run that failed, timed out,
  was cancelled or lost its client saved its partial exchange over it, so the answer was
  gone: `GET answers/<skill>/` answered 404, or served the stopped run's partial text.
  Now only a completed run replaces the stored answer. After a failed regenerate, a GET or
  a plain POST (`regenerate: false`) returns the kept answer with its own `run_id` and
  `generated_at`, and `regenerate: true` retries at once. An answer's first run that does
  not complete stores nothing: a cancelled or disconnected first run, which served its
  partial before, now answers 404. A run that parks on a deferred tool call serves no
  answer either, first run or regenerate: it answers 404 rather than its partial text.
  While a regenerate runs, `events/` replays only that run, never the kept answer.

## [0.103.1] — 2026-12-10

### Fixed

- **On an `AnswersServer`, the request a `deps_factory` receives lives for the run**, as it
  does on an `AGUIServer`. It is a copy of the reader's (or the shared tool-facing) request,
  and nothing held it once the factory returned, so a finalizer or weakref a factory tied to
  its request fired before the model was called whenever the returned deps did not keep the
  request. Both per-principal and shared skills are fixed.

## [0.103.0] — 2026-12-10

### Changed

- **The django-spec-agents floor is 0.40.0**, in the main dependency, the `mcp`, `specs`
  and `connectors` extras and the dev group, for `DefaultConversationStore(scope=...)`.
  Two mounts on default stores over one table that admit the same user listed each
  other's threads, and the agents directory's `inbox/` showed each such thread once per
  mount. Give each mount on a default store its own `scope` (its `id`), and `inbox/` lists
  each thread once; [One scope per mount](https://artui.github.io/django-ag-ui/agents-directory/#one-scope-per-mount)
  shows it. A system check warning, `django_ag_ui.W001`, names two mounts of one mounted
  `AgentsDirectory` that hold an unscoped `DefaultConversationStore`; mounts that never
  admit the same user silence it with `SILENCED_SYSTEM_CHECKS`.
  `AGUIServer.conversation_store` is the read-only accessor it reads.
- **The docs link the web component's contract as the contract django-ag-ui conforms
  to.** Each page that describes a surface the component reads (the run, threads, thread
  runs, runs, attachments, transcribe, tools, skills, the skill editor, routines,
  connectors, MCP Apps views, the agents directory and inbox, answers) links its
  `contract/<surface>` page and covers what django-ag-ui adds and how to configure it; the
  [home page](https://artui.github.io/django-ag-ui/) links the contract and the
  django-ag-ui profile.

## [0.102.0] — 2026-12-09

### Added

- **Every answer body carries `run_id` and `message_id`.** On `GET answers/<skill>/` and
  on a `POST` answered from the store, `run_id` is the run that produced the stored answer
  and `message_id` the id of the assistant message that is `text`; while the answer runs,
  `run_id` is the running run and `message_id` is `null`. Both are kept with the answer,
  and `run_id` is `null` only for an answer stored without them. The stored record keeps
  its data in the message's `metadata`, so a listed thread's preview is the answer, never
  the record.
- **`AnswersServer` takes `instructions_for_request`, `deps_factory` and `before_run`.** The
  first two were refused. `deps_factory` receives a request whose body is the built
  `RunAgentInput` JSON, so a chat mount's factory works unchanged; on a shared skill both
  hooks receive the shared run's tool-facing request, never the reader's.
  `before_run(request, skill, key, run_id)` runs after the subject resolves and before a POST
  starts a run, and may refuse it with a response; `throttle` still runs first. Its type,
  `BeforeRun`, is exported.
- **`AnswerSkill` takes `tools=` and `toolsets=`, so skills on one mount see different
  tools.** `tools=` names the only tools the skill's runs are offered, narrowing the mount's
  read-only set and never widening it; `toolsets=` are offered to that skill's runs alone,
  through the same read-only filter. A shared skill keeps `readOnlyHint` only. A single
  string for `tools=` is refused at construction. Both enter the answer's revision, so
  changing a skill's tool names or toolsets makes a new answer.
- **A run's `ctx.deps.call_context["answer_subject"]` is the resolved `AnswerSubject`**
  (the shared subject on a shared skill), so a host tool can restrict itself to the
  answer's subject. The framework does not enforce it.

### Changed

- **`AnswerSkill.revision` is now `AnswerSkill.revision_for(*instructions)`**, hashing the
  prompt, the skill's `tools=` and `toolsets=`, and the run's instructions.

### Fixed

- **A per-principal answer whose tool calls failed is served with `degraded: true`.** Only a
  shared answer recorded its failed tool calls, so a per-principal answer was always served
  as clean. Every answer run now records them (a call that raised, that the guard refused,
  or that returned an error), and `degraded` reads that record for both kinds.
- **An answer's `generated_at` survives a pruned run log.** It was read from the run log's
  last entry and went `null` once the log was pruned. It is now when the answer was stored,
  kept with the answer.
- **Changing an answer mount's instructions makes a new answer.** The key's revision hashed
  only the skill's prompt, so a changed `instructions=` left every stored answer current. It
  now hashes the prompt, the instructions the run gets (`instructions=`, the `SYSTEM_PROMPT`
  setting or the default) and what `instructions_for_request` returned. Every answer
  stored by an earlier release is stale once after upgrading, and runs again on its next
  POST.

## [0.101.0] — 2026-12-09

### Added

- **`AGUIServer` serves a capabilities document at `capabilities/`.** `GET` answers the mount's
  `agent_capabilities()` (camelCase) plus the web component contract's `contractVersion` and
  `surfaces`, naming each optional surface whose route is mounted, for a chat's
  `data-capabilities-url`. The route name is `capabilities`, always mounted, gated by the
  mount's policy like `tools/`; `CapabilitiesView` and `AGUIServer.capabilities_document()`
  are public, and `CONTRACT_VERSION` is in `django_ag_ui.constants`.
- **`agents/` entries carry `capabilities_url` and `connectors_url`.** The first is the
  mount's `capabilities/`; the second is `connectors/`, `null` without `connectors=`; the `connectors` surface is named
  by the same condition.

## [0.100.0] — 2026-12-08

### Added

- **`AGUIServer(guide_visible=)` hides a guide per caller, and may read the database.**
  `guide_visible(request, guide) -> bool` returning false withholds the guide from that
  run, recorded as `not_visible`. It runs once per guide per run in a worker thread
  (`sync_to_async(thread_sensitive=True)`), never on the event loop, on browser, queued and
  headless runs alike. A hidden guide's name never reaches the browser.
- **A guide the thread loaded stays offered on later runs from any route.** Each run reads
  the guides loaded through `load_capability` from the history it runs on, after its last
  compaction, and passes them as django-spec-agents' `kept`: a kept guide skips the route
  check, still needs its tools and `guide_visible`, and is never auto-loaded. A refused load
  keeps nothing, and an auto-loaded guide still drops on a route change. On a run whose
  history the client sends, the guide is back in the catalog (the client holds no guide
  body); on a resumed run's server-held history its loaded body is kept.
- **The `ag_ui.guides_offered` CUSTOM event names a run's guides.** Sent once, right
  after `RUN_STARTED` and before any text, when the run offers any guide: `{"names": [...]}`,
  every guide offered or loaded (kept ones included) in declared order, never a withheld
  guide's name and never guide text. `GUIDES_OFFERED_EVENT_NAME` and `guides_offered` are
  exported from `django_ag_ui`. Like `ag_ui.connectors_need_connect`, it is in the run's
  event log, replayed by `threads/<id>/events/`.
- **`GET threads/<id>/` has a new `guides_offered` field**, the union of the guides the thread's
  runs offered, first seen first (`[]` when none), so a page rebuilding a thread after a
  reload can tell a guide load from a skill load. Each save keeps one names-only record
  with the thread, as an `ag_ui.guides_offered` activity message that the read and the
  reconnect snapshot take out of `messages`. Only the server writes it: a record a client
  posts is dropped, never believed.
- **The run's guide selection is readable.** `AgentSession.guide_selection` is the run's
  `GuideSelection`, withheld guides and their reasons included, and the
  `django_ag_ui.agent` logger writes one `DEBUG` line of guide names and reasons per run,
  never guide text.

### Changed

- **Requires django-spec-agents 0.38.0**, for `GuideSelection.withheld` and `kept=`.

## [0.99.0] — 2026-12-08

### Added

- **Guides: operator procedures offered per page and per tool.** `AGUIServer(guides=,
  guide_budget=, guide_client_tools=)` takes django-spec-agents' `Guide`s (for example
  `load_app_guides()`). Each run offers a guide when its routes match the `route_id` of
  the request's `place` context entry (sent by agents-web-components 0.25.0) and the run has
  every tool it names, by exact name: the host's own tools, `read_attachment` only with an
  attachment store, `render_a2ui` only when the run renders A2UI, and the request's client
  tools. The route claim is read whatever `CLIENT_CONTEXT` says and only narrows. A
  route-matched auto-load guide is loaded into the instructions within `guide_budget`
  characters, after the operator text (`instructions_for_request` included) and before the
  fenced client context; the rest are deferred capabilities the model loads. No guide text
  reaches the event stream or a stored thread. Two guides of one name, or a guide named as
  a `SkillRegistry` skill or `create-skill`, raise `ImproperlyConfigured`; with
  `skill_policy=` a guide's name is reserved and a stored skill of that name is left out of
  the run. `server.check_guides()` returns the `check_guides` errors for the mount, for the
  host to register; it builds no model, so it runs without a provider key. Requires
  django-spec-agents 0.37.0.
- **The `ag_ui.connectors_need_connect` CUSTOM event names the connectors a run could not
  connect.** A connector that left the run for want of the caller's credential (a
  per-member connector never connected, or a shared one whose keyless connection failed)
  is announced once, after `RUN_STARTED` and before `RUN_FINISHED`, as
  `{"connectors": [...]}`, each entry the `connector` object a tool call carries, so the
  page can offer Connect. An unreachable connector is not named. Sent on every mount with
  `connectors=`; never stored with the thread. Exported as
  `django_ag_ui.connectors.CONNECTORS_NEED_CONNECT_EVENT_NAME` and
  `connectors_need_connect`.

## [0.98.0] — 2026-12-07

### Added

- **A connector's view may call its own connector's tools.** With
  `ConnectorMount(views=True)`, the `mcp-apps/` route answers `tools/call` for a
  `connector-<pk>` server: it resolves the connector through `policy.visible` on every
  call, as a read does, and calls through django-spec-agents'
  `ConnectorToolset.call_tool_for_view`, so the tool must be allowed, approved as listed
  now and visible to apps. A refusal is -32602 with its reason; an always-allow never
  covers a view's call. The editor's Test lists the tools only a view may call in
  `appTools`, off by default, and a `PUT` approves one sent back with `"appOnly": true`
  as the server lists it, never with the client's hash or view. `approvedTools` rows carry
  `appOnly`. A view call bounds the closing of its MCP session too, and a server slow to
  close no longer holds a finished call's result. A `PUT` refuses to always allow a tool
  held as app-only, even without `appOnly` (400 on `tools`). A read-only row of
  `connectors/available/` lists an allowed app-only tool in `appTools`, never in `tools`.
  Requires django-spec-agents 0.36.0.

### Fixed

- **A cancelled or failed run keeps the views it had shown.** The partial exchange a
  cancel, timeout or `RUN_ERROR` stores left out every `mcp-apps` activity, so a reopened
  thread lost views the reader saw live, first-party and connector alike. They are stored
  now, with the stamp and id they streamed under, where they streamed.

- **A connector view load reads the member's credential once.** The `mcp-apps/` route
  read the credential store itself, then `connector_view_toolset` read it again, so a
  credential revoked between the two reads connected without one, and a connector with
  `shared_credential` and no stored credential (a public server) was refused. The route
  now leaves the read to django-spec-agents and answers its `ConnectorNotConnectedError`
  with -32001 "Connect X to see this view". A shared-credential connector loads with no
  member credential. Requires django-spec-agents 0.36.0.

## [0.97.1] — 2026-12-07

### Fixed

- **A stored connector view keeps its connector stamp.** The `connector` and
  `connectDomains` a `ConnectorMount(views=True)` run adds to a connector's `mcp-apps`
  activity reached the stream only: the stored message was the adapter's own, without the
  stamp and under an id the stream never announced, so a reopened thread drew no connector
  view for anyone and sent no `mcp-apps/` read. The stored activity now carries the stamp
  and the id it streamed with, and a resumed run keeps both on the views stored before it.
  Views are paired with their stored copies by content, so a view that finishes
  streaming after a later call's view keeps its own. The stamp is the connector and its
  `connectDomains` as they were when the run ran, so narrowing `view_connect_domains`
  later does not reach a stored view; the `mcp-apps/` route still decides every read as
  the caller. A first-party view, and a connector view on a mount
  without `views=True`, are stored as before. Threads stored by 0.96.0 or 0.97.0 keep
  their unstamped views.

## [0.97.0] — 2026-12-07

### Changed

- **`django-spec-agents` floor raised to 0.35.0** (core and the `[mcp]`, `[specs]` and
  `[connectors]` extras, and the dev group): its `connector_view_toolset` closes the client
  a view load connects with, and its `connector_server_toolset` takes the `http_client=` the
  tool listing passes. `anyio>=4.7` is declared, which pydantic-ai-slim already requires.
- **A connector view is read through `connector_view_toolset`.** The `mcp-apps/` route no
  longer rebuilds the connector's toolset and its HTTP client by hand; django-spec-agents'
  helper builds them and closes the client when the read ends. A view load still opens one
  MCP session, and the answers are unchanged: a member with no credential is asked to
  connect, one whose credential cannot be read or refreshed is asked to sign in again.

### Fixed

- **Listing a connector server's tools closes the HTTP client it connected with.** The
  connector editor's listing built the connector's `MCPToolset` on a client the toolset
  borrows and never closes, so every listing left one client open. It now opens its own
  guarded client with `connector_http_client` and closes it when the listing ends, also
  when the listing is cancelled, through django-spec-agents'
  `connector_server_toolset(http_client=)`.

## [0.96.0] — 2026-12-04

### Changed

- **`django-spec-agents` floor raised to 0.34.0** (core and the `[mcp]`, `[specs]` and
  `[connectors]` extras).

### Added

- **Connector MCP Apps views, opt-in with `ConnectorMount(views=True)`.** Off by default:
  a mount that does not set it refuses every `connector-<pk>` server on `mcp-apps/` and
  stamps nothing, so its views stay withheld as before.
  - **`mcp-apps/` reads a connector's view** for a `serverId` of `connector-<pk>`: the
    connector is resolved through `policy.visible(request)` and must be enabled on every
    call, so one removed, hidden or turned off since the view was drawn answers nothing.
    Only `resources/read` is relayed, through `ConnectorToolset.read_view` (the approved
    `view_uri` only, `text/html;profile=mcp-app`, the view size and time limits), as the
    caller with their own or the shared credential; `tools/call` is `-32601`. Each read
    opens one MCP session on a client it closes, and `view_timeout` bounds the whole read,
    a token refresh included. An unconnected credential answers `-32001` "Connect
    <name> to see this view", and a store that raises or a token pair whose refresh fails
    `-32001` "Sign in to <name> again to see this view"; a refused URL or view is `-32602`
    with its reason; a server's own error passes through coded. The audit entry names the
    connector's `id` and `host`.
  - **The `mcp-apps` activity of a connector tool is stamped** with `content.connector`
    (the tool call's `{id, name, host, editable, sharedCredential}`) and
    `content.connectDomains`, the origins `ConnectorMount(view_connect_domains=)`
    (`(request, connector) -> list[str]`, default none) allows that connector's view.
- **The connectors editor's Test shows each tool's view**: every listed tool carries
  `viewUri` (its `_meta.ui.resourceUri`, or `null`) and `viewChanged`, true when the tool
  is approved but its view is not the one approved with it (including a tool approved
  before views). Sending a tool's `viewUri` back on the save approves it.

### Fixed

- **One unreadable connector credential no longer fails the connector list or the editor**: a
  store that raises for a connector (a rotated Fernet key, a decrypt error) is logged and that
  connector lists as signed out; the editor's Test and an approval answer `409` with
  `status: "needs_sign_in"` for it.
- **Approving a tool keeps its view, and only the editor approves one.** A `PUT` to
  `connectors/<id>/` rebuilt the snapshot from the browser's `{name, schemaHash}`, so every
  approval stored no view. A `PUT` with no `viewUri` on any tool lists nothing and keeps a
  held view only for a tool unchanged by name and `schemaHash`, so the panel's "always
  allow" save approves no view. A `PUT` where a tool echoes the Test row's `viewUri` lists
  the server and stores that tool as listed, view included, when its `schemaHash` and
  `viewUri` match. A tool no longer listed, or listed under another `schemaHash` or view,
  is `409` (`field: "tools"`, test again), a `viewUri` that is not a string or `null` is
  `400`, and a server that cannot be listed answers as the Test does (`422` refused, `502`
  unreachable). Nothing is saved when any check fails.
- **A view that cannot read its credential asks to sign in again.** On the view route a
  store that raises, or a token pair whose refresh fails, answered `-32603` "failed to
  load the view"; it is now `-32001` "Sign in to <name> again to see this view", as the
  editor's `409` `needs_sign_in`. A slow refresh is still `-32603`.
- **A raising `view_connect_domains` no longer fails the run's connectors.** It was called
  for every visible connector when the run began; it is now called once for each connector
  that offered tools, and one that raises is logged and gives that connector no domains.
- **A failed connector callback is logged.** The callback page caught the token-exchange
  error and showed the failure page without a trace in the server log; it now logs the
  exception with its traceback. The page is unchanged.
- **`docs/connectors.md` says the authorization popup needs the session.** `authorize/` and
  `callback/` open as top-level navigations with no `Authorization` header, so a header-only
  `get_user` answers `401` there; the page now names the two routes and shows a `get_user`
  that tries the header first and accepts the session on them only when it gave no user.
- **The connectors editor's Test works with a store that returns a `TokenPair`.** It
  connected with the pair itself and failed; it now reads the credential through
  `connector_credential` (refreshing a pair that is due) and connects through
  `connector_server_toolset`.

## [0.95.0] — 2026-12-02

### Added

- **Shared answers: one stored answer per skill, subject and version, read by every reader
  the skill's `subject` admits.** Opt in per skill with
  `AnswerSkill(shared_subject=...)`; per-principal answers and their keys are unchanged.
  - **`shared_subject(subject_id)`** takes no request and gives the label, version,
    context and canonical `AnswerSubject.id` (new field) every reader may be told.
    `subject(request, id)` stays the gate on every GET, POST and events request, and
    nothing else of its result is used. A shared `AnswerSubject` without `id` answers 500.
  - **The rows are owned by the mount**, `shared:<id>` (or `shared:<id>:<pk>` with
    `shared_user`), in the answer, the run claim and the run log. A mount with a shared
    skill needs `id=`.
  - **The run's tools are anonymous**: `ctx.deps.user`, `call_context["request"]` and the
    `mcp_server=` bridge see `AnonymousUser` on a request with no session, cookies or auth
    headers. **`AnswersServer(shared_user=)`** runs them as a service account instead,
    refused (500) unless active, not staff, not a superuser and without a usable password.
  - **A shared run keeps only `readOnlyHint` tools**; `read_only_tools=` names do not
    reach it.
  - **A degraded answer is kept and marked**: a finished shared run whose tool call
    raised, was refused or returned an error is stored, and its bodies carry
    `degraded: true`. There is no automatic retry.
  - **`AnswerSkill(can_regenerate=)`**: a predicate on the request. Without it, regenerate
    on a shared skill answers 403 and a per-principal skill allows it. Every answer body
    carries `degraded` and `can_regenerate`.
  - **`answers/<skill>/events/?subject=&after=`** (route `answer_events`) follows an
    answer's current run for both kinds, gated like the GET. `threads/<id>/events/` never
    serves a shared answer.
  - **One `AuditEvent` per shared run, `tool_name="answers.shared_run"`**, whose
    `arguments_repr` names the skill, canonical subject id, key, the triggering reader,
    `degraded` and the failed tool names; an errored shared run records it with `success=False`.
  - **A mount with a shared skill refuses** `DjangoSessionConversationStore` (the answer
    would live in one reader's session) and a host tool named `get_client_context` (a
    shared run keeps that name without a `readOnlyHint`).

### Fixed

- **An answer whose run timed out is no longer served as done.** The GET answered 200
  `done` with whatever the run streamed before the timeout, and a POST returned it instead
  of running again. A run that ended with a reason (timed out, errored, cancelled) now
  serves no answer, for either kind of skill.

## [0.94.0] — 2026-12-02

### Added

- **Team connectors: members list, connect and sign out; a connector may carry one shared
  credential.**
  - **`GET connectors/available/`** (`ConnectorListView`, route `connectors_available`),
    mounted with `connectors=` alone: every connector the caller sees, disabled ones too,
    each with `editable` (the policy's `can_write`), `sharedCredential` and the caller's
    `authorized`. An editable row is the editor's entry; a read-only row carries `id`,
    `name`, `host`, `enabled` and the allowed, approved `tools`, and never the `url`.
  - **`DELETE connectors/<id>/authorize/`** signs the caller out (`204`), CSRF-checked.
  - **`sharedCredential`** on the editor's create and entry: the credential is the
    connector's, kept under `user=None` through django-spec-agents' `credential_user` on
    every store call (the editor's entry, Test and remove; authorize, callback, sign out).
    Only a caller `can_write` admits connects or signs out a shared credential (else
    `403`). A `PUT` that changes it is a `400` on `sharedCredential`.
  - **`CONNECTOR_FIELD` gains `editable` and `sharedCredential`** on a connector tool's
    `TOOL_CALL_START` and approval interrupt, so an approval card knows a team connector
    without fetching the list.
- **`ConnectorMount(callback_origin=)`: the one origin the callback page posts to**.
  Behind a proxy that rewrites the host, the request's origin is not the opener's and the
  message was dropped; name the origin the browser sees. It defaults to the request's
  origin as before; `"*"` or anything but one `http(s)` origin is refused with
  `ImproperlyConfigured` when the mount is built.

### Changed

- **A stored "always allow" is honoured only in the runs of callers `can_write` admits**
  (django-spec-agents 0.33.0): a member using a team connector is asked on every call.
- **The `django-spec-agents` floor is 0.33.0** (the base dependency, the `mcp`, `specs`
  and `connectors` extras). Its `AbstractConnector` gains `shared_credential`: a
  consumer's concrete connector model needs a migration. Its `CredentialStore` gains
  `revoke_all`, which your store implements, and receives `user=None` for a shared
  credential.
- **Removing a connector revokes every credential it holds**: the editor's `DELETE
  connectors/<id>/` calls django-spec-agents' `delete_connector`, which asks the store's
  `revoke_all`, so every member's credential and the shared one go with it, not only the
  caller's.
- **A connector's URL still cannot change**: a `PUT` with another `url` stays a `400` on
  `url`, now documented with its remedy, remove and add again.
- **A bridged tool whose spec declares it read only reaches an answer run without being
  named in `read_only_tools`**: django-spec-agents 0.33.0 bridges the MCP `readOnlyHint`
  annotation.

### Fixed

- **An answer run never waits on an approval**. With `TOOL_GUARD` on, `AnswersServer`
  raises `ImproperlyConfigured` when `read_only_tools` names a tool the guard gates by
  name (a registry `@tool(destructive=True)` or a `REQUIRE_APPROVAL` name, unless exempt),
  so a mount that named one now fails at startup. Any other gated call, such as a bridged
  `ServiceSpec`, returns a denied tool result and the run answers without it, where it
  used to park on an approval the mount cannot answer.

### Verified

- **A connector tool call approved by a routine or a reviewer model is refused**: two
  tests drive a run through the connector mount with a `GrantedApprovals` and a
  `ReviewedApprovals` and assert the call fails with "Only the user can approve", so the
  person-only rule is pinned at the mount, not only in django-spec-agents.

## [0.93.0] — 2026-12-02

### Added

- **Connectors: remote MCP servers a user connects, in every run and in an editor.**
  `AGUIServer(connectors=ConnectorMount(policy=, store=, flow=))` takes django-spec-agents'
  `ConnectorPolicy`, your `CredentialStore` and your `AuthorizationFlow`
  (`django_ag_ui.connectors`; install `django-ag-ui[connectors]`). What it adds:
  - **Each run gets the caller's connectors.** They resolve when the run starts, off the
    event loop, after the MCP bridge, as `<prefix>__<tool>`; every name the run already
    offers (registry, bridge, specs, the agent's toolsets, the client's tools,
    `read_attachment`, `render_a2ui`) is claimed first. Every connector call asks the user,
    as django-spec-agents 0.31.0 enforces, unless the user always-allowed the tool and the
    policy's `can_always_allow` admits it; only a person's approval runs it.
  - **A connector tool's call names its connector.** Its `TOOL_CALL_START` and its approval
    interrupt carry `metadata.connector = {"id", "name", "host"}` (`CONNECTOR_FIELD`).
  - **`ag_ui.connectors_changed`** (`CONNECTORS_CHANGED_EVENT_NAME`), a CUSTOM event with
    `{"id", "name"}`, follows a connector saved or deleted during a run, once committed.
  - **The editor behind `connector_editor=True`**: `connectors/` lists and creates,
    `connectors/<id>/` updates (name and the reviewed tools: snapshot, allow-list and
    always-allow), turns off or on, and deletes (revoking the caller's credential), and
    `connectors/<id>/test/` lists the server's tools against the approved snapshot as
    `approved`, `changed` or `new`, turning none on. Only what `can_write` admits is
    listed or touched. A URL cannot change after create. Its writes are CSRF-checked
    unless the mount passes `csrf_exempt=True`.
  - **`connectors/<id>/authorize/` and `connectors/<id>/callback/`** delegate to the flow's
    `begin` and `complete` for any connector the caller sees, save the caller's
    credential, and end on a page that posts `ag_ui.connector_authorized` to its opener on
    the mount's own origin only.

  See [Connectors](https://artui.github.io/django-ag-ui/connectors/).
- **Answers: one-click, per-user answers about a subject, on their own mount.**
  `AnswersServer(registry, skills=[AnswerSkill(name, prompt, subject)], run_store=,
  conversation_store=)` serves `answers/<skill>/` and `threads/<id>/events/`, and no
  free-form endpoint: no `""` POST, `resume/` or `fork/`. See
  [Answers](https://artui.github.io/django-ag-ui/answers/).
  - **The server owns the run.** A POST `{subject, regenerate?}` builds the run from the
    skill's prompt, with `{label}` taken from the subject callable's `AnswerSubject`, no
    client tools, and the subject's `context` as fenced untrusted context. Tools, messages,
    state or context in the body change nothing. Only read-only tools reach the run:
    those whose `annotations.readOnlyHint` is true (a selector through `service_specs=`)
    and the names in `read_only_tools=`. The `mcp_server=` bridge carries no annotations, so
    its tools reach the run only when named. Every other tool is dropped.
  - **The subject callable is the permission check.** `subject(request, subject_id)`
    returns `AnswerSubject(label, version, context=None)` or `None`, which answers 404.
  - **The key is derived on the server** from the owner, the skill, its prompt's revision,
    the subject id and the version, so answers are per user and a changed version or
    prompt is a new answer. `GET ?subject=` answers `{thread_id, status, text,
    generated_at}` or 404; a current answer is returned with no run; a POST while it runs
    answers 409 with the `thread_id` for `events/`; `regenerate` deletes it, then runs.
  - `throttle=` applies to every POST. `connectors=`, `step_store=` and `firing_queue=`
    are refused at construction, and requests must be authenticated.
- **`DjangoAGUIView.serve(request, run_input)`** serves a run from a `RunAgentInput` the
  server built, and **`DjangoAGUIView.throttled(request)`** applies the mount's
  `throttle`; the answers mount uses both.

### Changed

- **The `django-spec-agents` floor is 0.31.0**, in the core dependency and the `[mcp]` and
  `[specs]` extras. The tool catalog `ToolsView` serves (`<prefix>tools/`) now carries a
  registry tool's `summary_template` (`@tool(summary_template="Search orders for {query}")`)
  and, per top-level argument, its `title`, `format`, choice labels as
  `oneOf: [{const, title?}]` and `x-hidden`, so a client can label a tool-call card from the
  call's arguments and show them readably. An entry with neither is unchanged. The
  "Tool metadata catalog" section of the concepts page describes every field. 0.31.0 also
  changes how connectors run (approval on every call, `<prefix>__<tool>` names); this
  package did not wire connectors before this release.

## [0.92.0] — 2026-12-01

### Added

- **`AGUIServer(spec_docstring_descriptions=True)` makes a spec's docstring the description of
  its tool**, for a mapping or a `SpecRegistry` given as `service_specs=`. It is forwarded as
  `docstring_descriptions=` to django-spec-agents' `build_spec_capability`. It is off by
  default, as in django-spec-agents 0.29.0: an undescribed spec emits
  `UndescribedToolWarning` and reaches the model with no description. A pre-built
  `SpecToolset` / `SpecCapability` carries its own `docstring_descriptions`, so combining it
  with this keyword raises `ImproperlyConfigured` at construction.

### Changed

- **The `django-spec-agents` floor is `>=0.29.0`** (the core dependency, `[mcp]`, `[specs]`
  and the dev group), which also takes django-service-specs 0.39.0 and django-spec-mcp 0.18.0
  in the lock. A spec tool whose own spec refuses the caller or the scope
  (`PermissionCheckDenied`), or whose run user has been deactivated (`PrincipalUnavailable`),
  now returns to the model as a failed tool result, `The <tool> tool refused the call: ...`,
  and the run continues; a refusal of a call's target, a bare `NotPermitted`, Django's
  `PermissionDenied` and a bridged `mcp_server=` refusal still end the run in `RUN_ERROR`. A
  tool's docstring is no longer its description unless asked for (see
  `spec_docstring_descriptions=` above): a `service_specs=` mapping with undescribed specs
  now offers those tools with no description; give them a `SpecToolset` with
  `descriptions=`, or opt in. The agent also sees a choice's stored value, not its
  display, which moved into the output schema as a `oneOf` of `const` and `title`.

## [0.91.1] — 2026-11-25

### Fixed

- **Text on both sides of a file part is stored as the two messages it streamed as, under
  their streamed ids.** The stored copy joined the two texts with a newline into one message
  under a fresh id, so a rating sent live on either piece named an id the thread never held,
  and the stored message's citation offsets counted into the joined text. Each stored piece
  now carries the id, citations and `model_id` its `TEXT_MESSAGE_END` carried; a tool call
  after the file part rides on the second piece, as it streamed. Server-held history dumps the
  same two pieces, so a resumed run keeps the stored ids; an answer a thread stored joined,
  before this release, is kept as that one stored message under its id.
- **A thread whose stored history holds an empty user message can be continued.** A stored
  user prompt whose content is an empty list, or holds only a `CachePoint`, raised
  `IndexError` while the history was rebuilt for the next run, so the run failed. Such a
  message now stays in the history as stored and is never taken for the turn the client
  resubmitted.

## [0.91.0] — 2026-11-25

### Added

- **An assistant message names the model that answered it, under the `metadata` key
  `model_id`**, both on its `TEXT_MESSAGE_END` and on the stored assistant message, beside
  `citations`. The value is pydantic-ai's `ModelResponse.model_id` (the configured id, such
  as `"openai:gpt-5"`), so a run that `ModelFallback` (or django-spec-agents'
  `build_model_fallback`) moved to another model names the fallback model, and each response
  names its own. The key is left out when pydantic-ai reports no id and on an assistant
  message holding only tool calls. **`model_fallback: true` rides beside it when a model
  other than the request's first one answered** (the step's first attempt, normally the
  agent's own model), and is absent otherwise, so a client can show the model only for a
  fallback answer. A turn split into several messages carries both keys on every piece. The
  mark is also kept on the response's own `ModelResponse.metadata` under the same key, so a
  stored copy and a replay of server-held history keep it. See
  [An assistant message names the model that gave it](https://artui.github.io/django-ag-ui/concepts/#an-assistant-message-names-the-model-that-gave-it).
- **A message no user wrote says where it came from, under the `metadata` keys `origin`
  and `task`.** `AGUIHeadlessRunner.start` and `run_to_first_stop` take
  `prompt_metadata=` and declare it with `accepts_prompt_metadata = True`, so
  django-spec-agents' `wake_thread` passes `{"origin": "wake"}`, and store it as the
  `metadata` of the run's user message, through a queued firing too.
  Each user entry of an enqueued-messages activity carries the metadata its part's
  `TextContent` was built with, which pydantic-ai drops: a child's report carries
  `origin: "task_output"` and a question `origin: "task_question"`, with `task` naming the
  task and holding the plain `body`, while `content` stays the framed text the model saw.
  The stored activity and a replay of server-held history keep both. Needs
  django-spec-agents 0.28.0. See
  [A message no user wrote says where it came from](https://artui.github.io/django-ag-ui/detached-runs/#a-message-no-user-wrote-says-where-it-came-from).
- **A skill editor entry says whose skill it is.** A skill policy may define an optional
  `scope(request, skill)` method, the one method of django-spec-agents' `SkillScoping`
  protocol (0.28.0). Each entry the `skills/editor/` endpoint answers with
  then carries the key `scope`, whose value is `"personal"` or `"shared"`. A policy
  without the method serves entries without the key, and so does a method that returns
  `None`. The `skills/` catalog is unchanged. See
  [User skills](https://artui.github.io/django-ag-ui/user-skills/#the-editor).
- **A user can steer, answer and cancel a live run's sub-agent tasks.** With a `run_store`,
  the mount serves four routes beside `threads/<id>/cancel/`, under the mount's own auth,
  CSRF and owner scope:
  `threads/<id>/tasks/` (`GET`, name `thread_tasks`),
  `threads/<id>/tasks/<task_id>/steer/` (`POST`, `thread_task_steer`),
  `threads/<id>/tasks/<task_id>/answer/` (`POST`, `thread_task_answer`) and
  `threads/<id>/tasks/<task_id>/cancel/` (`POST`, `thread_task_cancel`). `<task_id>` is the
  `taskId` the `ag_ui.subagent` steps carry.
  - **Request bodies, snake_case:** `steer/` takes `{"message": str}`; `answer/` takes
    `{"question_id": str, "answer": str}`, where `question_id` is the step's `questionId`;
    `cancel/` takes `{"force": bool}`, default `false`. `force: false` stops the task before
    its next model request, and `force: true` stops it at once. Text over 8000 characters is
    refused.
  - **Answers:** a `POST` answers `202` with an acknowledgement only, and the state arrives
    on the stream:
    - `{"thread_id", "task_id", "steered": true}`;
    - `{"thread_id", "task_id", "answered": true}`;
    - `{"thread_id", "task_id", "cancel_requested": true, "forced": bool}`.

    `GET` answers `200` with `{"thread_id", "run_id", "tasks": [...]}`. It lists each
    running top-level task this process can control (a remote task is not listed) as
    `{"task_id", "delegation_id", "agent", "status", "background", "question"}`. `question` is `null`, or `{"question_id", "question"}` with `truncated`
    when the question was cut.
  - **Refusals:** each is `{"error", "reason", "thread_id"}`, plus `"task_id"` on the
    per-task routes, where `error` is a sentence and `reason` is a code a client can word:
    - `400` `invalid`: the body is not a JSON object, or a field is the wrong type, blank
      or too long;
    - `404` `no_run`: the thread has no run in progress;
    - `404` `not_live_here`: the run is not live in this process;
    - `404` `no_task`: the run has no top-level task by that id that it delegated;
    - `409` `not_running`: the task has finished;
    - `409` `not_waiting`: the task is not waiting on that `question_id`;
    - `409` `remote`: the task runs on a remote worker.

    An anonymous caller gets `401` (`403` on a mount with `require_authenticated=False`,
    which has no owner to scope the run to), and the wrong method gets `405`.
  - **Where it reaches:** a live run and a detached run, both in the process serving the
    request, from any event loop. A run in another process, such as a queued-run worker or
    another web worker, answers `404` `not_live_here`; `threads/<id>/cancel/` still stops
    the whole run from anywhere.
  - **Bypassed checks:** a user's control does not pass through the harness listeners that
    may veto the model's own `message_task`, `answer_task` and `cancel_task`.
  - **What is not on offer:** a finished task is not resumed, and a nested task is not
    reachable.

  See [Task controls](https://artui.github.io/django-ag-ui/subagents/#task-controls).

### Changed

- **The `ag_ui.subagent` task steps carry the text, and say who acted.** This reverses
  0.90.0's "only that it happened". New keys inside `task`:
  - `steered` gains `message`, the steering text;
  - `question` gains `question`, the child's question;
  - `answered` gains `answer`;
  - `steered`, `answered` and `cancel_requested` gain `source`: `"model"` when the run itself
    acted (the parent model's tool, or a harness listener that answered a question),
    `"user"` when a task route did.

  Each text is cut to 8000 characters, with `truncated: true` beside it when cut. The
  `status` line of a user's act reads `<agent>: steered by you`, `<agent>: answered by you`
  or `<agent>: cancellation requested by you`. The steps are logged like every event, so
  the text persists in the run log and replays through `threads/<id>/events/`. It is still
  never materialised into messages.

- **Requires django-spec-agents 0.28.0** (base, `[mcp]` and `[specs]`), whose
  `HeadlessFiring.prompt_metadata` carries the wake line's mark across a queue, whose
  `wake_thread` passes it to a runner that declares `PromptMetadataRunner`, and whose
  `report_frame` builds the marked report parts.

## [0.90.0] — 2026-11-24

### Added

- **`SubAgentObserver` follows `SubAgents(task_control=...)` tasks.** With task control a
  delegation opens when the task's run starts (`TaskStartedEvent`) and closes when it
  settles: `SUBAGENT_FINISHED` for a completed task, `SUBAGENT_ERROR` for a failed one,
  and `SUBAGENT_ERROR` with `code: "cancelled"` for a cancelled one. Backgrounding,
  steering, a question, its answer, a cancellation request and a remote retry are new
  `ag_ui.subagent` steps (`backgrounded`, `steered`, `question`, `answered`,
  `cancel_requested`, `retried`) with `tool: null` and a `task` key naming the task. The
  steering message, the question and the answer are not sent. A resumed task opens a new
  delegation with a fresh `subagentRunId`. Built on the harness's current event names
  (`TaskSteeredEvent`, `TaskQuestionAskedEvent`, `TaskCancelRequestedEvent` and the rest).
  See [Task control](https://artui.github.io/django-ag-ui/subagents/#task-control).
- **A child's tool calls also ride the protocol's `TOOL_CALL_*` events**, tagged with the
  delegation's `subagentRunId`, between its `SUBAGENT_STARTED` and its close. The
  `ag_ui.subagent` `CUSTOM` steps stay beside them as the carrier for a live status line.
  **A host on the web component takes 0.15.0 or newer before adopting this release:** older
  releases draw each tagged child call as the parent's own tool card and dispatch it after the
  run, so a child tool named like a frontend tool would run in the browser.
  See [The same tool calls also ride tagged `TOOL_CALL_*` events](https://artui.github.io/django-ag-ui/subagents/#the-same-tool-calls-also-ride-tagged-tool_call_-events).
- **An assistant message carries its citations.** pydantic-ai's `TextPart.citations` reached
  neither the stream nor the stored conversation. `TEXT_MESSAGE_END` now carries them at
  `metadata.citations`, which `@ag-ui/client` 1.0 folds onto the assistant message, and the
  stored assistant message carries the same key. The value is a list of pydantic-ai's
  `Citation` in its JSON form: `sources` (`{kind: "web", url, title, excerpts}` or
  `{kind: "document", document_id, title, excerpts}`) and `anchor`
  (`{kind: "content" | "marker", start, end}`, or `null` when the provider gave no position).
  `start` and `end` count UTF-16 code units into the message's whole `content`, so
  `content.slice(start, end)` is the range in JavaScript. A message with no citations has no
  such key. The stored copy indexes the stored text, which joins a file part's two sides with a
  newline where the stream sends two messages. The model never sees citations from history.
  The web component does not draw them yet. See
  [An assistant message carries its citations](https://artui.github.io/django-ag-ui/concepts/#an-assistant-message-carries-its-citations).

### Changed

- **A message a run took in through `RunContext.enqueue` is stored as the activity it
  streamed as.** pydantic-ai streams each delivery as an `ACTIVITY_SNAPSHOT` of type
  `pydantic_ai_enqueued_messages`, under the id `enqueue` returned. The web component draws
  it as user bubbles captioned "Added during the run". The stored conversation held it as a
  plain `role: user` message under a fresh id instead. So a reload showed a tool's words as the
  user's own, uncaptioned, and a reloaded client posted them back as the user's prompt. A
  completed run now stores each delivery the stream showed as that activity, under that id
  with that content. This covers both a delivery beside a tool's result and one in a request
  of its own, including after `set_enqueue_priority`. A delivery the dump does not hold whole,
  in stream order, leaves every delivery of the run as dumped. A message removed with
  `dequeue` never streams and is never stored.

  **What changes for the model.** `@ag-ui/client` leaves activities out of the messages it
  posts, so after a reload a client no longer sends the delivery back, just as a live client
  never did. The stored thread still keeps it. A client that does post the activity has it loaded once as the delivered messages.
  `ENQUEUED_MESSAGES_ACTIVITY_TYPE` in `django_ag_ui.constants` names the type.

- **A sub-agent's tagged messages are never the parent's history.** A tool round tagged with
  `subagentRunId` is left out of the run's stored conversation. A posted message carrying
  `subagentRunId` (which `@ag-ui/client` sends back) is dropped before the run loads it, so it
  never reaches the parent model as its own tool call.

- **A run `DetectLoops` stops names the loop in its error.** A main or headless run that
  `DetectLoops(action="error")` stops (pydantic-ai-harness's `LoopDetectedError`) records its
  error as `The run was stopped in a loop (<pattern>): <message>`, the text a stopped child
  session already ends with, where it recorded the bare message. The run still ends as an
  error with the same code, and the client still sees the withheld message unless
  `TOOL_FAILURE.INCLUDE_DETAIL` is on.

- **Requires django-spec-agents 0.27.0** (base, `[mcp]` and `[specs]`), whose
  `AgentConfig.loop_detection` is the `DetectLoops` a run's loop error comes from. It brings
  django-service-specs 0.37.0 or newer.

- **Checked on pydantic-ai 2.70 and recorded here.** An assistant message split at reasoning or
  at compaction is stored under each piece's streamed id.

### Fixed

- **A stored activity survives the next turn's save.** `@ag-ui/client` leaves activities out
  of the messages it posts, and the save after a client-managed turn stored what was posted.
  So every compaction, chart, A2UI surface, suggestion and enqueued delivery a thread held was
  dropped on the next turn. The run now keeps each stored activity in place, as far as the posted
  turns agree with the stored ones by id. An edited prompt keeps the activities of the turns
  before it. A resubmitted prompt drops those of the run it replaces. A client that posts
  activities keeps its own list. Only the stored thread changes, not what the model sees. See
  [A stored activity survives the next turn](https://artui.github.io/django-ag-ui/concepts/#a-stored-activity-survives-the-next-turn).
- **A background delegation no longer closes at its receipt.** Under task control,
  `delegate_task(background=True)` returns while the child keeps running; the observer
  closed the delegation on that return, so the child's steps arrived after its
  `SUBAGENT_FINISHED`. It now closes when the task settles.
- **No delegation is left open at the run's end.** One still open at `RUN_FINISHED` or
  `RUN_ERROR` is closed first with `SUBAGENT_ERROR` carrying `code: "unfinished"`, since
  `@ag-ui/client` refuses `RUN_FINISHED` while one is open and a delegation panel would
  never settle after `RUN_ERROR`. Anything announced after either is dropped.

## [0.89.0] — 2026-11-24

### Added

- **A reattach in the process that owns a detached run follows it from memory.** Each
  server now keeps the runs it owns, keyed by owner, thread and run id. A
  `threads/<id>/events/` stream that lands in the owning process subscribes to the run,
  reads the log once for its replay, then takes each newly logged entry from the owner, with
  no further log reads. Until now every viewer read the run's state and log twice a second,
  even in the process that owned the run. Each event arrives once across the seam from replay
  to live. The replay passes `@ag-ui/client`'s `verifyEvents` from any `after`, on this path
  and on the store path. A reattach elsewhere, or by an anonymous request, reads the store
  as before. See
  [How a reader follows a run](https://artui.github.io/django-ag-ui/detached-runs/#how-a-reader-follows-a-run).
- **`LIVE_REATTACH` turns the in-memory path off** (`build_ag_ui_config(live_reattach=False)`).
  It is on by default, and a miss reads the store either way. Turn it off for a deployment
  where a reattach never reaches the owning process. See
  [`LIVE_REATTACH`](https://artui.github.io/django-ag-ui/configuration/#live_reattach).

### Changed

- **A reattach in another process waits on the run store instead of sleeping.** Where the
  run store is a django-spec-agents `WatchableRunStore` (`DefaultRunStore` is one), a stream
  with nothing new waits on its `wait` for up to ten seconds, then reads again. A store
  without `wait` is read every half second, as before. A run whose owner died is still seen
  as failed once its lease lapses, at the wait's timeout rather than the next half-second
  poll. The thread list stream keeps its two-second poll, because `wait` watches one run's
  log and the list changes on events no run log records.
- **Tool-call argument deltas and reasoning deltas are merged in the run log**, as text
  deltas already were: consecutive deltas of one tool call (by `toolCallId`) or one
  reasoning message become one entry, cut about every half second while deltas keep
  arriving; the last one is written with the next event. A long tool call writes a few log
  entries instead of one per token. Text and reasoning deltas sharing a
  `messageId` stay apart.
- **Requires django-spec-agents 0.26.0** (base, `[mcp]` and `[specs]`), for
  `WatchableRunStore`. Its own floors (`pydantic-ai-slim>=2.69`, `django-spec-mcp>=0.14.0`)
  are unchanged; `[specs]` now brings django-service-specs 0.35.0 or later.

### Documentation

- **Log writes stay awaited; a background writer was considered and rejected.** It would
  take a slow database off the live stream, but a crash would lose the unwritten tail. A
  lost claim, which the store reports by refusing a write and which is what cancels the run,
  would also surface a flush late. See
  [Why the log write is awaited](https://artui.github.io/django-ag-ui/detached-runs/#why-the-log-write-is-awaited).

- **The sub-agents page imports `pydantic_ai_harness.sub_agents`.** pydantic-ai-harness renamed
  the module from `subagents`, and the old path now warns on import. The new path exists at the
  `[harness]` floor (0.69), so the snippet works on every supported harness. See
  [Sub-agents](https://artui.github.io/django-ag-ui/subagents/).

## [0.88.1] — 2026-11-23

### Documentation

- **A host declares the capabilities its mount cannot see by overriding
  `AGUIServer.agent_capabilities()`.** The method was public in 0.88.0 and `AgentsDirectory`
  already calls it on the mount, so a subclass that starts from `super()` and adds, for
  example, `multiAgent.subagents` for sub-agents passed through `capabilities=`, is what that
  entry serves. This release documents the seam, with its traps (`model_copy` does not
  validate, so pass the SDK's models; an update replaces a sub-model whole; the field is
  `subagents`), and pins it with a test. No API change. See
  [Adding what the mount cannot see](docs/agents-directory.md#adding-what-the-mount-cannot-see).

## [0.88.0] — 2026-11-23

### Added

- **A waiting thread row names the run that answers it.** On a mount that serves
  `resume/<run_id>/` (one with a `step_store=`), a `waiting` row of `threads/`, and of the
  `AgentsDirectory` `inbox/`, carries `run_id`, the parked run's id, so a client answers an
  approval from the row alone. A row not waiting, and a mount without `step_store=`, carries
  no `run_id`; child rows never do. The `run_id` assumes the mount's stores are scoped alike.
  ETag and SSE are otherwise unchanged. See
  [Thread status](docs/detached-runs.md#thread-status).

- **Each `agents/` entry declares its mount's AG-UI capabilities.** `AgentsDirectory`
  entries gain `capabilities`, the protocol's `AgentCapabilities` under its camelCase wire
  keys, built by the new `AGUIServer.agent_capabilities()` as the SDK's own model from the
  mount's configuration: `transport.resumable` from a run store and a run timeout (a run
  detaches on both), `humanInTheLoop` approvals and interrupts from an enabled tool guard
  (not under `agent_factory=`), `reasoning.supported: false` when reasoning is not
  forwarded, `multimodal.input.file` from an attachment store with no
  `ATTACHMENT_ALLOWED_TYPES`, `multiAgent.supported` from `inbound_queue=`,
  `execution.maxExecutionTime` from the run timeout, and `identity` from `name=` and
  `description=`; `transport.streaming` and client-provided `tools` always. What a mount
  cannot know is left out, which the protocol reads as undeclared. See
  [Agents directory](docs/agents-directory.md#capabilities).

## [0.87.0] — 2026-11-23

### Added

- **`AgentsDirectory`: one host-mounted view over several mounts.** Built from the host's
  `AGUIServer` instances and mounted once, it serves `GET agents/`, each mount the caller
  may use with its `id`, `name`, `description` and the URL of each list-level route
  (`endpoint`, `tools_url`, `threads_url`, `runs_url`, `skills_url`, `skill_editor_url`,
  `routines_url`, `attachments_url`, `transcribe_url`, `null` when unmounted), and
  `GET inbox/`, every admitted mount's own `threads/` rows, each with `agent_id`, merged
  newest first, with the same ETag polling and SSE as `threads/`. Which mounts a caller sees
  is each mount's own policy, run on its own copy of the request, so a token mount and a
  session mount each list under their own principal; when none admits, `401` (or `403`
  when every denial was `403`). See [Agents directory](docs/agents-directory.md).

- **`AGUIServer` seams the directory reads**, public for a host too: `namespace`,
  `routes()` (the route names it mounts), `admits(request)` (its policy's deny status, on a
  copy of the request) and `thread_rows(request, limit=)` (its `threads/` rows with
  `agent_id`, or the deny status).

- **Deleting a parent thread keeps its child sessions, across mounts.**
  `AGUIServer(child_threads=)` takes a callable returning the `AGUIHeadlessRunner` built
  from the mounts, which takes `index=` (a `ChildSessionIndex`) and answers
  `children(agent_id, thread_id, principal)` and `delete_thread(agent_id, thread_id,
  principal)`; the mount's `unlinks`, `unlink_parent()` and `delete_conversation()` are
  the seams it calls. `DELETE threads/<id>/` then records a cancel on every descendant
  whose run holds its thread, in its own mount, leaves an idle or parked one as it is,
  clears each direct child's `parent` in the child's mount, and deletes the thread last; a
  child in a scope no mount serves raises `LookupError` before anything changes, which the
  route answers `409`. `GET threads/<id>/children/` lists the thread's children in every scope with `thread_id`,
  `agent_id` (the child's scope) and the status keys of a thread row, without
  `last_read_at`. A runner with `index=` refuses a mount whose conversation store has no
  `unlink_parent`. Without `child_threads=`, `DELETE` deletes the one thread as before.
  See [Delete a parent](docs/detached-runs.md#delete-a-parent).

### Changed

- The `threads/` list's ETag, `304` and SSE handling moved into one helper the inbox
  shares; `threads/` answers exactly as before. `ThreadsView` is built once per server
  rather than on every `urls` read.

## [0.86.0] — 2026-11-23

### Added

- **A thread row names its parent.** Each row of `GET <mount>threads/` carries `parent`,
  `{"thread_id", "scope"}` for a child session (the scope being the parent's agent id or
  store scope, `null` in an unscoped store) and `null` for a thread of its own, read from
  the conversation's `ConversationMeta.parent` with or without a run store.

- **`RUN_STARTED` names a resumed or forked run's source as `parentRunId`.** pydantic-ai's
  adapter never sets the protocol's lineage field, so a client saw a branch only through
  `runs/`. The mount now stamps the source run's id on every run of the `resume/` and
  `fork/` routes, and keeps a `parentRunId` the adapter sets itself. A headless run is
  stamped with the runner's `parent_run_id`: a child session's first `RUN_STARTED` names
  the parent run that started it, and a `wake_thread` resume that answers a parked
  question names the parked run, whether the run starts in process or on a worker.

- **`AGUIHeadlessRunner` takes `parent_run_id` and `routine_id`**, the keywords
  django-spec-agents 0.25.0's `HeadlessRunner` passes on every child start, wake and
  routine firing, on `start` and `run_to_first_stop`; without them each of those raised
  `TypeError`. `routine_id` is saved on the thread's conversation before the run starts,
  as `parent` is, and kept by later runs that name none. A queued start carries both to
  the worker in its `HeadlessFiring`.

- **A routines editor on the agent mount.** `AGUIServer(routine_model=, id=)` takes a
  django-spec-agents `AbstractRoutine` subclass and mounts `routines/` (list, create),
  `routines/<id>/` (replace, pause or resume), `routines/<id>/run/` (fire it now on the
  model's sweep queue, into a fresh thread) and `routines/<id>/runs/` (its firings).
  It serves the caller's own routines on the mount's `id` that the policy's `can_write`
  admits; any other id is a `404`. A grant that holds a destructive tool is a `409`
  naming it unless the write's `confirmDestructive` names it too, and the list's
  `grantable` says which tools are destructive. A run that saves a routine sends
  `ag_ui.invalidate` with the keys `routines` and `routines/<id>` once the
  write commits. Each row of `threads/` carries `routine`, `{"id", "name"}` when a firing
  of one of the caller's routines on the mount started the thread, read from the
  conversation's `ConversationMeta.routine_id`, else `null`; every firing's row is named,
  in one routine query per page. `runs/` lists each firing, newest first: the one the
  routine records, with its run id and queue state, then the earlier threads among the
  caller's newest `thread_list_limit` whose conversation names the routine, with `runId`
  and `state` `null`. See `docs/routines.md`.
  `run/` locks the routine's row and re-checks that its last firing is done and that
  `can_run` allows it, so two clicks at once fire it once, and it enqueues inside the
  transaction that records the firing. It fires a paused routine once, which stays
  paused. `routine_model=` without the `[specs]` extra raises an `ImportError` naming
  it, and a `preapprovedTools` that is not a list of names is a `400` naming the field.
  `ROUTINES_KEY`, the key a routine write invalidates, is exported.

### Changed

- **A run's pydantic-ai run id is its AG-UI run id.** The mount hands `run_input.run_id`
  to the adapter, so `RunContext.run_id`, which a tool or a spec reads and which
  django-spec-agents' `start_session` reports as a child's `parent_run_id`, is the id the
  client sees on `RUN_STARTED`, the run store and `runs/`. It was a fresh UUID7 the client
  never saw. An empty `runId` is not handed on, as pydantic-ai refuses one. The id is the
  client's choice: a capability that keys per-run state on `RunContext.run_id` sees it, unique
  per owner only where a run store refuses a reused one.

- **The floor is `django-spec-agents>=0.25.0`**, in the core dependency and the `[mcp]`
  and `[specs]` extras, for `ConversationMeta.routine_id`, the `HeadlessFiring` fields and
  the runner keywords above. It passes through 0.24.1, whose `wake_thread` acks a parked
  child's answers only once the run it resumes has started and never enqueues them
  again, so a wake whose start fails leaves the answers pending under their own ids.

## [0.85.0] — 2026-11-21

### Fixed

- **A run finishes against django-spec-agents 0.24.0.** 0.84.0 recorded a park as one
  `RunWaiting`, which 0.24.0's `RunStore.finish(waiting=...)` refuses with a `TypeError`,
  so every run finish failed on a fresh install. The floor is now `django-spec-agents>=0.24.0`.

- **A replay of a first run still in flight shows the user's turn.** The conversation row
  is saved only when a run ends, so `threads/<id>/events/` opened mid-run on a new thread
  sent a `MESSAGES_SNAPSHOT` without the question. The logged `RUN_STARTED` now carries
  the run's new turn in `input`, and the snapshot includes it. A finished run's replay is
  unchanged.

- **A skill policy's `scanner` now reaches the editor and the run.** The mount wrapped the
  policy in a `ReservingPolicy` that dropped `scanner`, so django-spec-agents 0.24.0's scan
  never ran. A flagged create or update through the editor is a `400` with `"field"`, and
  `docs/user-skills.md` shows passing `scanner=` through the policy.

- **A refused edit leaves the thread's status as it was.** An edit or regenerate of a
  turn compaction dropped is now refused before the run is claimed, and a detached one is
  never queued, so the thread keeps the status its last run left instead of reading
  `failed` / `error` until the next turn. A queued fork the worker refuses, its source
  thread having moved on since it was queued, gives its claim back the same way. The
  stream still ends in `RUN_ERROR`.

- **An answer that leaves a parked call open is refused, and the park stands.** Against a
  thread parked on several calls, a resume naming only some of them completed the run
  and dropped the rest. The resume route and the plain route now answer `400` with the
  calls left `unanswered`, and a headless or queued `answers=` raises the new
  `PartialAnswerError`, both before the claim.

### Changed

- **`AGUIServer.claim_queued` takes `answers=` in place of `answering=`**, the answers'
  call ids, so a queued answer is checked against the park before it is enqueued.

- **A parked run keeps every call it waits on.** A run that defers several calls records
  a `RunWaiting` for each, approvals first, instead of the first only; a thread row's
  `interrupts` lists one per call and a headless `RunStop.waiting` is the same tuple.

## [0.84.0] — 2026-11-21

### Added

- **The skill editor's `400` names its field.** A refused write answers
  `{"error": ..., "field": "<key>"}` when one key of the write broke the rule (`name`,
  `description`, `body`, `userInvocable`, `modelInvocable` or `enabled`), from
  django-spec-agents' `InvalidSkillError.field` and the editor's own type checks, so a
  client can put the message under that input. A refusal no one key caused (a body that
  is not a JSON object) keeps `{"error": ...}` with no `field` key.

- **Thread rows carry their run status.** With `run_store=`, each `threads/` row gains
  `status`, `last_read_at`, `reason` when `failed`, the protocol's `interrupts` list when
  `waiting` (ids `int-<tool_call_id>`, `destructive` and `kind` under `metadata`) and
  `agent_id`, all read from the run store. The list answers `If-None-Match` with `304`
  (weak, listed and `*` tags match, so it survives `GZipMiddleware`), and under ASGI
  `Accept: text/event-stream` streams the same body on each change for up to five
  minutes, then ends so `EventSource` reconnects and re-authenticates; under WSGI that
  request is answered as a poll. Both answers carry `Vary: Accept`.
  `POST threads/<id>/read/` marks a thread read, and `AGUIServer(name=, description=)`
  adds an `agent` object to the list body, described by the newly exported
  `MountIdentity`.

### Fixed

- **A compacted thread reloads with every earlier turn.** A resumed or forked run
  rebuilt its stored conversation from the source run's snapshot, which a compaction
  strategy had shortened, so a reloaded thread lost the turns the model no longer saw
  (a 26-message thread reloaded as 7). The row now keeps the full transcript under its
  stored ids, while the model still gets only the compacted history. A run that
  compacts its own earlier steps stores every reasoning, tool call and result it streamed,
  in streamed order and under the ids it streamed them with. The harness summary stays
  out of the row. An edit or regenerate of a turn the compaction
  dropped now ends in `RUN_ERROR` before the run starts, with the row unchanged.

## [0.83.0] — 2026-11-19

### Changed

- **The skill editor is CSRF-checked by default.** `SkillEditorView` no longer follows
  the server-wide unstated `csrf_exempt=`, which resolved to exempt: a mount that left
  it unset now answers a cross-site JSON write without a CSRF token with `403`, where
  0.81.0 and 0.82.0 let it through (the `415` on a non-JSON write only stopped a form
  post). Existing mounts that call the editor from a client sending no token must send
  the CSRF token, or pass `csrf_exempt=True` to `AGUIServer` (or the view) to keep the
  old behaviour; that also exempts every other endpoint of the mount, as it always did.
  An explicit `csrf_exempt=True` exempts the editor and an explicit `False` checks it.
  The threads, attachments and run endpoints are unchanged.

## [0.82.0] — 2026-11-18

### Added

- **A detached browser start runs on a worker.** `AGUIServer(firing_queue=)` queues a
  browser run that asks to detach: the POST claims the thread, keeps the whole
  `RunAgentInput` (client tools, state, context, `forwardedProps`, the A2UI catalog) and
  the run it resumes as the first entry of the run's log, enqueues an unchanged
  `HeadlessFiring` and answers `200 {"thread_id", "run_id"}`. The worker reads the input
  back by `run_id` and starts it as the POST would have; the events replay skips the kept
  entry, so `events?after=0` is the run's first view. The mount needs what a headless run
  needs and `RUN_TIMEOUT_SECONDS`, and refuses at construction otherwise.
  The spec's permissions are checked when the start is enqueued, after the claim: a
  refusal (`NotPermitted`, or Django's `PermissionDenied`) answers `403` and gives the
  claim back through django-spec-agents' `ResumableRunStore.release`, so the thread keeps
  the state it had, a park included, and the parked run can still be resumed. A run store
  that cannot release finishes the claim as an error. A headless `answers=` start of a
  parked question takes the same two guards: it claims the thread only while it is still
  parked on the run it read, so of two answers to one park the model runs once (the other
  raises `ThreadBusyError`, or `RunNotParkedError` once that run has ended), and a start
  that fails after its claim, a refused queued enqueue included, gives it back and keeps
  the park.
- **`threads/<id>/events/` reads a run's log, from any process.** On a mount with a run
  store, `GET ...?after=<seq>` with `Accept: text/event-stream` replays the thread's
  current or last run and follows it to its end: its `RUN_STARTED`, a
  `MESSAGES_SNAPSHOT` of the stored conversation plus the run's messages at `after`, the
  start of each item still open there, then each later event with an SSE `id:`. The
  replay passes `@ag-ui/client`'s `verifyEvents` from any `after`, checked against
  `@ag-ui/client` 1.0.4, and `after=0` waits for a queued run's first event. A run whose
  log holds no `RUN_FINISHED` or `RUN_ERROR` closes on a `RUN_ERROR`. Without that
  header the route answers JSON pages of raw entries with the next `after`, a `done`
  flag and an `ETag` that answers `If-None-Match` with a `304`.
- **`threads/<id>/cancel/` records a cancel** for the thread's live run through
  `AGUIServer.request_cancel` (`202`, or `404` with no run in progress); the run's owner
  acts on it when it next renews its lease.
- **A run that ends on deferred calls parks.** On a mount with a run store it finishes
  `waiting` with a `RunWaiting` (`kind`, `summary`, `tool_call_id`, `destructive`) for the
  first deferred call, approvals first, built with django-spec-agents'
  `build_run_waiting`; the thread reads `waiting`, and a headless `RunStop` carries the
  record. Gated calls and questions park every run; a browser run's own client tools park
  only a detached run, since a connected client answers them. With parks recorded,
  `wake_thread` resumes a child parked on a question when its answer arrives, which 0.81.0
  could not.
  A parked run's answer resumes it through `resume/<run_id>/`: on park the session saves
  one interrupted snapshot of the run's messages, since pydantic-ai-harness'
  `StepPersistence` skips a history ending on an unanswered deferred call, and the route
  loads it only while the run store shows that run as the `waiting` run of the thread the
  request names; a resume or a fork of it onto another thread answers `404`, so an approval
  runs once. On a `ResumableRunStore` the resume claims the thread with `resumes=`, won only
  while the thread is still parked on that run, so of two resumes of one park (a double
  click, two tabs), connected or queued, one runs the approved call; the other answers
  `409` naming the live run, or `404` once it has ended.

### Changed

- **django-spec-agents floors at 0.23.0**, for the base requirement, the `[mcp]` and
  `[specs]` extras and the dev group: `ResumableRunStore` (`claim(..., resumes=)` and
  `release`) and `HeadlessFiring.inbox_mark` first ship there.

### Fixed

- **Mail that arrives while a queued headless start waits for a worker wakes its
  thread.** The worker took the thread's inbox mark when it picked the run up, so a
  message enqueued between `start` and the pickup was below the mark and never woke the
  thread. The start now takes the mark at enqueue, sends it as the firing's `inbox_mark`
  and, on a mount with an inbound queue, keeps it as the run log's first entry (an
  `ag_ui.queued_input` the events replay skips), which the worker reads back, since
  `run_headless` does not pass it on. A detached browser start does the same.

## [0.81.0] — 2026-11-18

### Added

- **`answers=` on `AGUIHeadlessRunner.start` and `run_to_first_stop`**, and in the queued
  firing: a caller that passes them resumes the thread's stored history with
  `DeferredToolResults(calls=answers)` and no new prompt, in this process or on a worker.
  `wake_thread` resumes a parked thread this way only once a park is recorded as
  waiting, which this mount does not do yet: a run that parks is recorded as completed.
- **A browser run on a child's thread reports that the user joined** (`user_joined=True`).
- **A headless run wakes its thread after its end is recorded** through django-spec-agents'
  `wake_thread`, when mail arrived during the run, so a message that landed after its last
  read starts the thread again. A run that waits for its result (a worker's, or
  `start_from_sync`'s) runs the woken run to its first stop before it returns. Mail
  already pending at the run's start, a failed run, and a browser run wake nothing.
- **`TOOL_CALL_RESULT` and the stored `ToolMessage` carry `metadata.answered_by`.** A call
  whose result part holds `metadata["answered_by"]` (a reviewer's or a routine's answer to
  an approval) is stamped in `metadata` only. A resumed run copies the mark back from the
  source thread's stored messages, since upstream's dump drops it. A mark on a
  client-posted `ToolMessage` is dropped on every browser run, and in client-managed mode
  the marks the thread stored are lent back. No store change.
- **User skills: a per-caller catalog, an editor endpoint and a skills-changed event.**
  `AGUIServer(skill_policy=...)` takes a django-spec-agents `SkillPolicy` over your
  `AbstractSkill` model. The `skills/` catalog then lists each caller's enabled,
  user-invocable stored skills after the registry's, as `{name, title, description}`
  with no `prompt`, so a pick sends `/name`; a registry skill wins a shared name.
  `SkillsView` takes the same `policy=`. Every run gets the caller's stored skills
  through `StoredSkills`, read from `deps.call_context["request"]`, and
  `skill_authoring=True` adds the runtime's authoring tools. `skill_editor=True` mounts
  `SkillEditorView` (exported from `django_ag_ui`) at `skills/editor/` and
  `skills/editor/<id>/`: `GET` lists the skills the caller may write with their bodies,
  `POST` creates, `PUT` replaces and `PATCH {"enabled": ...}` turns a skill off or on. A skill the caller cannot see or
  write is a `404`; a broken rule is a `400`, a refused write a `403` and the skill cap
  a `409`, and none carries a body. The mount reserves the registry's skill names, so
  no stored skill can take one. A run that saves a stored skill sends the CUSTOM event
  `ag_ui.skills_changed` (`SKILLS_CHANGED_EVENT_NAME`), `{"name": ...}`, once the save
  commits. The editor is CSRF-exempt by default, like the threads endpoints, and refuses
  a write that is not `application/json` with `415`. A pick of a skill that is
  user-invocable but not model-invocable adds its body to that run's instructions: the
  latest user message must open with its `/name`. See the User skills page.

### Changed

- **A queued runner serves child sessions.** The `ValueError` for `capabilities=` stays,
  but 0.21.0's child-session tools pass none, so a child's start enqueues like any other.

### Fixed

- **A child session's first run keeps its parent's bounds.** django-spec-agents 0.21.0
  starts a child with `lineage=` only and leaves composing `child_lineage_for` to the
  runner, which 0.80.0 did only from the second run on, so with 0.21.0 a child's first run
  had no `ChildLineage`, no `ChildReport` and no spend budgets. `AGUIHeadlessRunner` now
  composes them on every run, in process or on a queued worker, and the floor is
  `django-spec-agents>=0.21.0`. 0.80.0 is not yanked: upgrade to this release.

## [0.80.0] — 2026-11-18

### Added

- **An `mcp-apps/` route relays an MCP Apps view's calls.** `AGUIServer` mounts it beside
  `tools/`, under the same authorisation and CSRF policy. `POST {serverId, method, params}`
  with `tools/call` or `resources/read` finds the toolset whose `id` is `serverId` among the
  agent's toolsets and the request's `mcp_server=` bridge (`"mcp"`), unwrapping wrapper
  toolsets, and calls its `call_tool_for_app` / `read_resource_for_app` as the request's
  user. It answers `{result}` or a coded `{error}`, audits every call, and never touches the
  conversation. A remote pydantic-ai `MCPToolset` needs an explicit `id=` and acts as its
  own identity; see the MCP Apps views page.
  `mcp_apps_throttle=` on `AGUIServer` gives the route its own limiter; the run
  endpoint's `throttle=` does not reach it.
- **A headless start can run on a worker.** `AGUIHeadlessRunner(server, queue=...)` takes a
  django-spec-agents `FiringQueue`. `start` claims the thread, saves a child's parent and
  lineage, and enqueues `run_headless` with the claimed `run_id`, so it returns the run the
  thread's state names and refuses a busy thread at the call with `ThreadBusyError`. The
  worker's `run_to_first_stop(run_id=...)` takes the claim up, or raises the new
  `ClaimLapsedError` once `queued_lease=` (ten minutes by default) has passed; a cancel
  recorded while the run waited ends it there, before it starts. A queued start refuses
  `capabilities=`. `start_from_sync` serves sync callers; with no queue it
  runs the start to its first stop. Browser runs are not queued. See
  [Queued runs](docs/queued-runs.md).
- **A headless child keeps its parent and lineage.** `AGUIHeadlessRunner.start` and
  `run_to_first_stop` take `parent` as a django-spec-agents `ThreadRef` (any scope, so a
  child on another agent) and `lineage` as a `ChildLineageRecord`, and save both on the
  child's conversation before `start` returns, so `DefaultChildSessionIndex` lists the
  child under its parent from then on. Below this release `parent` was accepted and
  dropped. A later run's save names neither, which the store leaves alone.
- **Every run of a child session keeps its parent's bounds.** A browser turn into a
  child thread, a resume after an approval and a headless wake each rebuild the stored
  lineage with `child_lineage_for` and compose it: the run sees only its parent's tools,
  a tool the parent gated asks for approval, and its settle enqueues a report on the
  parent's inbound queue. `AGUIServer` takes `inbound_queue=` (needs `id=`) and
  `child_spend=`; a run of a child thread on a mount with no queue raises
  `ImproperlyConfigured`, and a headless or queued start that names a `lineage` there
  raises it at the call, before it claims the thread.
- `RUN_LEASE`, `QUEUED_RUN_LEASE` and `RUN_HEADLESS_SPEC` in `django_ag_ui.constants`:
  how long a run's claim on its thread holds unless renewed, how long a queued run's claim
  waits for a worker, and the spec name a queued start enqueues under.

### Changed

- **django-spec-agents floors at 0.20.1**, for the base requirement, the `[mcp]` and
  `[specs]` extras and the dev group: child-session lineage (`HeadlessRunner.start`'s
  `ThreadRef` parent and `lineage`, `Conversation.lineage`, `child_lineage_for`) first
  ships in 0.20.0, and 0.20.1 adds `HeadlessFiring.run_id`, which a queued start
  enqueues, and a child's report that pydantic-ai-harness 0.70 no longer drops. 0.20.0 floors pydantic-ai-slim at 2.69, so this package's pydantic-ai-slim
  floor moves from 2.66 to 2.69 and the `[harness]` and `[code-mode]` extras' from 0.66 to
  0.69 (each harness release pins pydantic-ai-slim to its own minor).
- **`DjangoAGUIView.start_headless` takes a required `prepare=`.** It claims the thread,
  awaits `prepare(run_input)` for `(run_input, capabilities)`, and composes the returned
  capabilities before its own; `adopt=True` starts a run whose claim is already held.
  A caller of the view's method passes `prepare=` (one that returns
  `(run_input, [])` keeps the old behaviour); `AGUIServer.start_headless` is unchanged
  for its callers.

### Removed

- **`AGUIServer.load_history`.** `AGUIServer.start_headless` loads the thread's history
  itself once it holds the claim; read a thread's messages from the conversation store.

### Fixed

- **A run-store mount served under WSGI answers with the whole run.** The view started
  the run on the loop that served the request, which ends when the view returns, so the
  run was cancelled and the response was an empty 200. Under WSGI the run now starts on
  the loop that drains the buffered response.
- **A run's stream ends after its end is recorded.** Under ASGI and WSGI alike, the last
  item a subscriber reads now follows the run store's record of how the run ended (and,
  for a run cut short, its finalizing), so a client that sees the end can start the
  thread's next run at once.
- **A held text delta reaches the run log when a run is cancelled or fails.** Consecutive
  deltas of one message are merged before they are logged, and the last one was dropped
  on a cancel or an error. A run that fails before its end (a run-store append that
  raises included) now also closes its stream stages and is finalized: its partial
  exchange is stored and audited. A run whose end had already streamed is not finalized
  twice.
- **A headless run keeps no events in memory.** Nothing subscribes to a run the server
  started itself, yet every event was queued for a subscriber until the run ended. The
  owner now starts detached.
- **A provider compaction keeps the id it streamed under on pydantic-ai 2.68 and later.**
  From 2.68 the streamed `ACTIVITY_SNAPSHOT` carries the `canonical_system` stamp the
  stored copy carries, and the transcript matched a streamed activity to its stored copy
  by stripping the stamp from the stored side only, so an OpenAI compaction was saved
  under a fresh id and a resumed client saw it twice. The stamp is now set aside on both
  sides.
- **A headless start claims its thread before it loads the history.** It loaded first,
  so a run of the same thread that finished in between had its messages saved over by the
  new run. The claim now comes first, and a history that fails to load gives the thread
  back (the run is recorded as an error) rather than holding it until the lease lapses,
  as does an agent that fails to build.

## [0.79.0] — 2026-11-17

A minor release with no migration. Three floors move: pydantic-ai-slim to 2.66 (three
security advisories), django-spec-agents to 0.16.0 and pydantic-ai-harness to 0.66. It
adds a run timeout, detached runs and two more compaction strategies.

### Added

- **`RUN_TIMEOUT_SECONDS` bounds a run.** `DJANGO_AG_UI["RUN_TIMEOUT_SECONDS"]` (or
  `build_ag_ui_config(run_timeout_seconds=...)`) is passed as pydantic-ai's `timeout=` on
  every run. A run that passes it is a cancel on the wire: `RUN_FINISHED` with a `cancelled`
  outcome for a client declaring AG-UI 1.0, a bare `RUN_FINISHED` otherwise, never a
  `RUN_ERROR`. The partial transcript is stored and the run is audited. Off by default.
- **Detached and headless runs.** `AGUIServer(run_store=...)` takes a django-spec-agents
  `RunStore`. With one, an authenticated run claims its thread, so a second start on a
  running thread gets a `409` naming the run. Each run's AG-UI events are written to the
  run's log, with consecutive text deltas merged. A client may ask a run to outlive its
  connection with `forwardedProps.detach`, on a mount with `RUN_TIMEOUT_SECONDS` (nothing
  else can stop it); a run that did not ask is still cancelled when its client
  disconnects. `AGUIHeadlessRunner` implements `HeadlessRunner` over mounts
  keyed by the new `AGUIServer(id=...)`. It refuses at startup a mount it cannot own a
  run through, refuses an anonymous principal, and requires `timeout=`. A mount with no
  run store behaves as before.
- **`RelevanceCompaction` and `CompactOnRequest` are documented mount options.**
  pydantic-ai-harness's judge-ranked strategy and its model-requested strategy (the
  `compact_context` tool) go in `capabilities=` beside `SlidingWindowCompaction`, wrapped
  in `CompactionObserver` for the live `compaction` activity. Tests through the endpoint
  check that each one compacts a long thread on the wire and that the stored transcript
  reloads under the same ids.

### Changed

- **django-spec-agents' floor is 0.16.0**, for the base requirement and the `[mcp]`
  and `[specs]` extras: the run store and headless runner a detached run is built on
  first exist there, and the package imports them. 0.16.0 floors pydantic-ai-slim at
  2.66, as this release does.
- **The `[harness]` and `[code-mode]` extras floor pydantic-ai-harness at 0.66.**
  Each harness release from 0.52 pins pydantic-ai-slim to its own minor, so 0.66 is the
  lowest that installs beside the 2.66 core floor, and the compaction capabilities
  this release wires (`RelevanceCompaction`, `CompactOnRequest`) first ship by then.

### Fixed

- **A kept prompt keeps its stored id after a summarizing compaction.** A summarizing
  strategy keeps the first prompt and writes its summary after it. On the next run,
  pydantic-ai merges the two into one request, and its dump then gave the prompt's id to
  the summary, or dropped it when a kept prompt followed. A resumed thread then stored that
  prompt under a fresh id. The ids lent back from the stored conversation now cover user
  messages, matched by content, while a prompt already under a stored id keeps it.

### Security

- **pydantic-ai-slim's floor is 2.66.** pydantic-ai 2.66.0 fixes three advisories on
  the AG-UI adapter path this endpoint runs every request through:
  GHSA-r879-rxgj-3g75 (a submitted message loaded in quadratic time),
  GHSA-4cj4-hgwf-4hc4 (a reloaded tool result shaped like a file part rebuilt as a
  file) and GHSA-7494-925c-rrxv (a client's frontend tool schemas expanded
  exponentially when inlined). Installers can no longer resolve an affected release.
  No code path in the package reads a 2.66 symbol, and the provider extras need no
  floor of their own: the base requirement is installed with each of them.

## [0.78.0] — 2026-11-15

### Added

- **A2UI surfaces, opt-in.** `DJANGO_AG_UI["A2UI"] = {"ENABLED": True}` (or
  `build_ag_ui_config(a2ui_enabled=True)`) with the new `[a2ui]` extra
  (`ag-ui-a2ui-toolkit`) gives a run a `render_a2ui(surfaceId, components, data)`
  tool when the client posts its catalog under `A2UI_SCHEMA_CONTEXT_DESCRIPTION`.
  A call is validated against that catalog and its declared protocol; an invalid
  one is a retry and paints nothing, a valid one emits an `a2ui-surface`
  `ACTIVITY_SNAPSHOT` identical to `@ag-ui/a2ui-middleware` 0.0.16's. The catalog
  id comes only from the client's entry, and `"1.0"` is stamped only when the
  catalog declares it. Enabling it without the extra fails at mount.
- **A surface action becomes a user turn.** On an enabled endpoint,
  `forwardedProps.a2uiAction.userAction` is appended to the run as a user message
  before it starts, so a run needs no other new message. The turn is a contract a
  client may keep in its own history: `id` is `a2ui-action-user-` + hex SHA-256 of
  the `runId`, `name` is `a2ui_action_context_` + unpadded base64url of the same
  digest, `role` is `user`, and `content` is `userMessage` and a blank line (only
  when it is a non-empty string), then `A2UI user action:\n` and the action as
  compact JSON, keys in received order, non-ASCII unescaped. The id and name are
  the identity the server dedupes on, so a client copy whose content differs is
  the same turn; a malformed action is ignored.
- **`a2ui_activity(operations, *, message_id=None)`**, `A2UI_ACTIVITY_TYPE` and
  `A2UI_SCHEMA_CONTEXT_DESCRIPTION` are exported.
- **`render_a2ui` ships the middleware's usage guide.** The guide text for the
  catalog's protocol (`@ag-ui/a2ui-middleware` 0.0.16, compared with the
  middleware's own in a test) is the tool's instructions, so the tool's
  description refers to nothing a client must post, and the guide does not count
  against `RUN_CONTEXT` `MAX_CHARS`.
- **A `render_a2ui` name conflict no longer ends the run.** A client tool of that
  name is replaced by the server's, as the middleware does; a tool of that name on
  the host (registry, toolset or spec) is kept, and the server's is not
  offered. A catalog whose components are not all objects, or that is nested past
  the JSON parser, offers no tool.

## [0.77.0] — 2026-11-15

### Changed

- **An over-long `threadId` or `runId` is a `400` before the stream opens**, not
  a `200` that ends in `RUN_ERROR`, and an over-long run id on `resume/` or
  `fork/` is that `400` rather than a `404`. The view asks each store through
  django-spec-agents' `preflight_identifiers`, so the model is not called and
  nothing is written; the body is `{"error": ..., "code": "identifier_too_long"}`.
  A custom store without `check_identifiers` is skipped and still refuses inside
  the stream, as before.
- **`ScopedStepStore` forwards `check_identifiers`**, with its prefix applied to
  `run_id`, only when the inner store has it, and reports a refused `run_id` at
  the length the client sent.
- **django-spec-agents is floored at 0.15.0**, core, `[mcp]`, `[specs]` and the
  dev group, for `preflight_identifiers`.

### Fixed

- **A resume against a store that refuses the thread id while reading it is a
  `400`**, not a `500`: `IdentifierTooLongError` from `exists()` or `load()`
  before the stream opens is answered like the preflight.
- **`MANAGE_SYSTEM_PROMPT="client"` now reaches the event stream.** The adapter's
  stream dropped upstream's `manage_system_prompt` and `preserve_file_data`, so
  enqueued messages lost a client-owned system prompt. It now builds the stream
  from every init field of upstream's own, so a field upstream adds is not
  dropped.
- **A `code` is stamped on a `RUN_ERROR` only**, no longer on any event the
  error path yields.

### Documentation

- **The `timeout=` paragraph names both outcomes by protocol version**: a
  cancelled `RUN_FINISHED` for a client declaring AG-UI 1.0, a bare one
  otherwise. `RunTimedOut` is a cancel on the wire; `timed_out` stays
  server-side and the web component infers no timeout from it.
- **`INCLUDE_USAGE` documents the provider and model disclosure** and the usage
  fields (`totalTokens`, cache and reasoning counts), and that usage covers
  this run only.

## [0.76.0] — 2026-11-15

### Added

- **A `RUN_ERROR` says what kind of failure it was in its `code`**, AG-UI 1.0's
  optional field, even when `TOOL_FAILURE["INCLUDE_DETAIL"]` redacts the
  message. The codes are `error`, `timed_out` (the run raised a `TimeoutError`)
  and `identifier_too_long`; `interrupted` is reserved for a detached run whose
  worker went away, which no run here produces yet. The message stays redacted,
  and with `INCLUDE_DETAIL` on the code rides beside the exception's words.
- **`INCLUDE_USAGE` puts the run's token usage on `RUN_FINISHED`**, AG-UI 1.0's
  `usage` field, as Pydantic-AI's `AGUIAdapter.include_usage`. Off by default,
  so nothing changes until a mount opts in; also
  `build_ag_ui_config(include_usage=...)`. A run that ends in `RUN_ERROR`
  carries no usage, as upstream sends none there.

## [0.75.0] — 2026-11-14

### Changed

- **django-spec-agents is floored at 0.14.0**, core, `[mcp]`, `[specs]` and the
  dev group alike: the release whose default stores refuse an id longer than its
  column with `IdentifierTooLongError` before they write. It floors
  django-service-specs at 0.33.0 under `[specs]`.
- **pydantic-ai-slim is required with `[ag-ui]` again**, not `[ui]`. The
  `[ag-ui]` extra capped ag-ui-protocol below 1.0 from 2.47 to 2.62, which held
  pydantic-ai-slim back under this package's protocol floor; 2.63.0, already the
  floor, lifted the cap. The resolved versions do not change (pydantic-ai-slim
  2.66.0, ag-ui-protocol 1.0.0), and the `ag-ui-protocol>=1.0` floor stays.

### Fixed

- **An over-long `threadId` or `runId` ends the run in a plain `RUN_ERROR`.**
  The response stays `200`, because the store refuses at its first write, after
  the stream has opened; the run ends in `RUN_ERROR` with `code`
  `identifier_too_long` and a message naming the field and its limit, which
  `TOOL_FAILURE["INCLUDE_DETAIL"]` does not redact. No row is written, and the
  exchange is not saved to the conversation store when the step store refused. A
  `runId` counts the `scope:` prefix `ScopedStepStore` adds. Before, an
  over-long thread id broke the stream with an exception escaping the response
  after the model had run (on PostgreSQL a `DataError`), and an over-long run id
  ended in the redacted generic `RUN_ERROR`.
- **The threads view answers a store's `IdentifierTooLongError` with a `400`**
  naming the field and its limit, on `GET`, `PATCH` and `DELETE`, instead of a
  `500`. On the default store an over-long id is not found, so `GET` and `PATCH`
  stay `404`.

### Documentation

- The API reference's docstrings are restored, after the comment-budget sweep had cut them.
- The charts guide says pushed follow-up chips are not in the stored thread either, and
  the configuration guide says where a transcription clip goes and that none is kept.
  `suggestions_activity()`'s docstring no longer claims chips persist and a reload
  puts them back.

## [0.74.0] — 2026-11-03

### Changed

- **django-spec-agents is floored at 0.6.2**, core, `[mcp]` and `[specs]`
  alike. A call the `mcp_server=` server refuses for permission (JSON-RPC
  `-32006`) now ends the run in `RUN_ERROR`: the bridge raises Django's
  `PermissionDenied`, which the failure policy passes through. Below it the
  refusal was a failed call the default `TOOL_FAILURE` policy redacts, and the
  run finished as though the model had only been told no. A business-rule
  refusal still streams as a failed call.

### Removed

- **`drf_mcp_server=` and the `[drf-mcp]` extra**, deprecated in 0.73.0 for
  `mcp_server=` and `[mcp]`. `AGUIServer`, `DjangoAGUIView` and `ToolsView`
  raise `TypeError` for the keyword as for any they do not take, so a mount
  still passing it fails at construction rather than on its first request once
  django-spec-agents drops `DRFMCPToolset`. The per-run deprecation warning
  goes with it. Register the tools on a django-spec-mcp `MCPServer` as kernel
  specs and pass that as `mcp_server=`.

### Fixed

- **A stored activity keeps the id it streamed under.** A completed run stored
  each activity under a fresh id rather than the `messageId` of its
  `ACTIVITY_SNAPSHOT`, and a resumed or forked run minted another one on every
  save, so pydantic-ai's `pydantic_ai_compaction` activity, which the client
  had materialised under the streamed id, was a different message after a
  reload. Activities are now matched as answers and reasoning are: on a
  completed run by position among the streamed activities of the same type,
  only when the counts agree and every pair has the same content, leaving
  aside the `canonical_system` the stored copy of a compaction carries and its
  snapshot does not (always there for OpenAI); on a resume or fork against the
  source thread's stored row, per type, by the same position-and-content rule
  with the row allowed to hold more: the row must hold at least as many
  activities of the type as the snapshot, the first of them pair with the
  snapshot's by position, and only when every pair's content is equal does each
  take its pair's id. The stored copy and the resumed dump both carry the
  `canonical_system`, so a resume compares them as they are, and the stored
  copy keeps it. An activity is never lent an id from another position of the
  row, or when the row holds fewer; the type keeps fresh ids instead. An
  activity an `ACTIVITY_DELTA` changed is matched to nothing, so its type keeps
  fresh ids.

## [0.73.0] — 2026-11-03

### Added

- **`AGUIServer(mcp_server=...)` and the `[mcp]` extra.** A
  [django-spec-mcp](https://github.com/Artui/django-spec-mcp) `MCPServer` passed
  as `mcp_server=` has its tools bridged into the agent in process through
  django-spec-agents' `MCPToolset`, acting as the request's user, and listed in
  the tool catalog by their `display_name`. A refusal streams as a failed call
  carrying the service's sentence. `pip install "django-ag-ui[mcp]"` installs
  `django-spec-agents[mcp]`. `DjangoAGUIView` and `ToolsView` take the same
  keyword.

### Changed

- **django-spec-agents is floored at 0.6.0**, core and `[specs]` alike, the
  first release with `MCPToolset` and `build_tool_catalog(mcp_server=)`, which
  `ToolsView` now calls on every mount.

### Deprecated

- **`drf_mcp_server=` and the `[drf-mcp]` extra**, removed in the next minor.
  `AGUIServer(drf_mcp_server=...)` warns `DeprecationWarning` naming
  `mcp_server=`, and still bridges a drf-mcp server through `DRFMCPToolset`,
  which django-spec-agents now deprecates too. Moving means registering the tools
  on a django-spec-mcp server as kernel specs and passing it as `mcp_server=`.
  Passing both keywords raises `TypeError`.

## [0.72.0] — 2026-10-31

### Added

- **`AgentSession(source_messages=...)`.** The source thread's stored
  conversation, for a resumed or forked run: the snapshot's messages are stored
  under the ids it holds for them. `DjangoAGUIView` loads it from the
  conversation store, as the acting user, on every resume or fork where the
  source run's thread is known, which costs one extra row load there.

### Changed

- **pydantic-ai-slim is floored at 2.63**, the first release whose adapter can
  take a stored history as the conversation (`manage_message_history="server"`).
- **A resumed or forked run holds its history on the server.** It runs on the
  snapshot plus only the client's new turn, the messages posted after its last
  assistant or reasoning message, so sending the whole transcript and sending
  only the new turn reach the run alike. A new turn whose message carries the
  id of a stored user message is that message resubmitted (an edit, a
  regenerate, a retry): the history is cut just before it, keeping the tool
  results that stored turn carried, and the run replaces the turn instead of
  adding a copy. A client that posts a genuinely new message under an id the
  thread already used now replaces that message. The stored thread reads the
  way the run did: the kept history, then the new turn as posted, minus a tool
  result the kept history already answers, which the run drops too. Tool results
  answering no pending call, and a client's compaction parts, never reach the
  run and are stored as posted. The client's messages before the new turn never
  reach the run at all, which also closes the class of forged history the 0.71.0
  floor patched.
- **The stream carries `TEXT_MESSAGE_START`'s `role` again, and a new
  `protocolVersion` on `RUN_STARTED`**, as pydantic-ai 2.63 writes them. The wire fixture
  at `tests/fixtures/subagent_progress_stream.json` is regenerated with them,
  and its pre-2.60 recording is retired, since the floor no longer reaches it.

### Fixed

- **A resumed run sent a replayed transcript to the model twice.** A client
  that posts its whole conversation on a resume, as a third-party AG-UI client
  does, had the snapshot's turns prepended to its own copy of them: the model
  saw every earlier message twice, and the thread was stored with them twice.
- **The earlier messages of a resumed or forked thread keep their ids.** Not
  only an earlier run's answers, which 0.68.3 named as stored under fresh ids,
  but everything the snapshot dumps without one: a response that called tools,
  reasoning, and a tool result the client posted ahead of another, which
  pydantic-ai folds into one message keeping only the last id. Each now takes
  the id the source thread's stored conversation holds for it, so a rating
  keyed by an answer's `messageId` still finds it after the next save. Matched
  in order and per kind, never looked up out of order, and an id is lent once:
  a row that was deleted, overwritten or describes another conversation leaves
  fresh ids. **A fork keeps the source's
  ids**, so one id can name a message in two threads; key anything attached to
  a message by thread and message id together.

## [0.71.0] — 2026-10-31

### Security

- **pydantic-ai-slim is floored at 2.58 (GHSA-5pfm-2g3g-gh85).** A resumed or
  forked run hands the adapter its stored snapshot as `message_history`, and
  with server-side history present the adapter drops client-submitted
  compaction parts. Below 2.58 it dropped them after stripping unresolved tool
  calls from the end of the client's messages, so a client could arrange its
  history to leave a tool call of its own last and have the run execute it,
  with the client's arguments, before any model request. Arguments were still
  validated against the tool's schema, and a destructive tool under
  `TOOL_GUARD` still deferred to an approval interrupt, because the guard
  flags it when the run prepares its tools, which happens on this path too.
  That interrupt is answered by the same client that wrote the call, so it is
  a confirmation step rather than a barrier, and a tool the guard does not
  gate ran outright. Held by
  `test_a_resumed_run_never_executes_a_tool_call_the_client_wrote`.

### Removed

- **Python 3.10.** `requires-python` is `>=3.11`. pydantic-ai has required 3.11
  since 2.55, so on 3.10 the resolver could only install a pydantic-ai below
  the fixed release; keeping 3.10 would have meant shipping it on the exposed
  versions. A project that stays on 0.70.x for 3.10 remains exposed, and the
  advisory's mitigations apply there: authorize inside each tool against the
  acting user, and put tool guardrails in `before_tool_execute`.

## [0.70.0] — 2026-10-26

### Changed

- **`service_specs=` serves django-service-specs specs.** The dependency on
  `django-spec-agents` is floored at 0.2.0, where its toolset reads every spec
  through the kernel, and the cap below 0.2.0 is lifted. A mapping passed as
  `service_specs=` holds the kernel's `ServiceSpec` and `SelectorSpec`, read
  through `kernel_spec`, and a registry is the kernel's `SpecRegistry`. The
  `[drf-mcp]` bridge is unchanged and still takes drf-services specs, since that
  is what an `MCPServer` registers.
- **The permission pre-check reads the spec's `permissions`.** A spec that
  declares none is refused at construction, as before, and the message now says
  how to declare an open one, `permissions=[Unrestricted()]`, where it named
  `permission_classes`. A value the kernel cannot read as a spec raises
  `TypeError` naming the tool, rather than the kernel's error naming only a type.
- **The default deps carry the run's request.** `AgentDeps.call_context` holds
  `{"request": request}`, which the toolset hands to every spec callable
  declaring `request`. A `deps_factory` replaces the default deps, so one
  serving spec tools passes `call_context={"request": request}` itself, or
  those callables receive `None`.

### Removed

- **The `[spec-tools]` extra.** Name `[specs]`, which now installs the kernel
  alone: neither `djangorestframework-services` nor
  `djangorestframework-pydantic-ai` arrives with it, and the dev group no longer
  installs either directly.

### Fixed

- **`service_specs=` without the `[specs]` extra names the extra.** The
  permission pre-check imports the kernel, which only that extra installs, and
  an install without it failed with a bare `ModuleNotFoundError`. It now raises
  `ImportError` saying to install `django-ag-ui[specs]`.
- **A retried tool call no longer streams `outcome: "retried"`.** From
  pydantic-ai 2.60 a tool's `ModelRetry`, or arguments that fail validation, is
  recorded as the call's own `ToolReturnPart` marked `outcome="retried"` rather
  than as a `RetryPromptPart`, and that value was forwarded verbatim, on the
  live `TOOL_CALL_RESULT` (top level and in `metadata`) and on the stored copy a
  replayed thread reads. That broke the documented contract that a retry is
  not a failure and carries no outcome, so a client branching on whether an
  outcome is present read a retry as a call that had ended in something other
  than success. A retry is unmarked again on both pydantic-ai shapes, live and
  stored.
- **A sub-agent's retried tool call is reported as not landing.** The
  `ag_ui.subagent` `tool_result` step decided `ok` by looking for a
  `RetryPromptPart`, so under pydantic-ai 2.60 and later a child's retry was
  reported as `ok: true` and "returned". It is `ok: false` and "failed" again,
  as it is on older releases.

## [0.69.1] — 2026-10-23

### Fixed

- **`django-spec-agents` is capped below 0.2.0.** From 0.2.0 its `[specs]` extra
  brings no drf-services and its toolset serves kernel-declared specs only, while
  this release imports drf-services for the `service_specs=` permission pre-check
  and hands drf-services specs to the toolset. Unbounded, a fresh install would
  resolve 0.2.0 and `AGUIServer(service_specs=...)` would fail with
  `ModuleNotFoundError: No module named 'rest_framework_services'`. The core
  dependency, `[specs]`, `[spec-tools]` and the dev group all carry the ceiling;
  the minor that adopts 0.2.0 lifts it.

## [0.69.0] — 2026-10-21

### Changed

- **The agent runtime is django-spec-agents.** The dependency on
  `django-pydantic-agent` becomes `django-spec-agents>=0.1.0`, which merges that
  package with `djangorestframework-pydantic-ai`: the host keeps its layout under
  `django_spec_agents`, and the spec toolset is `django_spec_agents.spec_tools`.
  0.1.0 is held equal in behaviour to django-pydantic-agent 0.28.2 and
  djangorestframework-pydantic-ai 0.36.1 on every call a spec answers. What a
  run can see change is the registered tool names below, a `description=`
  override on a registered tool now reaching the model, the attachments
  toolset's id (`django-spec-agents-attachments`), and the `django-spec-agents: `
  prefix on a model or failure-policy error. The names this package re-exports
  keep their spelling, so `from django_ag_ui import ToolRegistry` needs no edit.
  A project importing either old package directly moves those imports to
  `django_spec_agents` and `django_spec_agents.spec_tools`, and the second is
  not a rename: `AgentDeps`, `QueryParam` and `UrlKwarg` are not exported there,
  the toolset's `query_params=` and `url_kwargs=` keywords and their per-tool
  forms are gone in favour of a spec's own `reads=`, and the toolset logs to
  `django_spec_agents.spec_tools` rather than `rest_framework_pydantic_ai`. The
  installation guide's section on moving lists each.
- **The reference store app moves with it.** A project listing it changes its
  `INSTALLED_APPS` entry to `"django_spec_agents.contrib.store"` and runs
  `migrate` once: the new app's one migration renames the store's tables in
  place, and it needs django-pydantic-agent's own store migrations applied
  first. The attachment storage alias, the session key and the
  `django_pydantic_agent.audit` and `django_pydantic_agent.failure` loggers keep
  their names, so existing settings, sessions and `LOGGING` keep working.
- **`[specs]` is the extra for `service_specs=`**, installing
  `django-spec-agents[specs]`. `[spec-tools]` still installs for this minor,
  pulling in `django-spec-agents[specs]` and `djangorestframework-pydantic-ai`,
  and a `SpecToolset` or `SpecCapability` built from the old package is still
  served when passed as `service_specs=`. The next minor removes `[spec-tools]`.
- **A registry tool is offered under its registered name.** The agent now offers
  a tool registered with `@tool(registry, name="...")` under that name, where it
  offered the function's own name before, so the name the model calls, the
  approval prompt this endpoint folds in from `confirm=` and the guard's gate
  finally agree. Anything that named such a tool by its function name,
  `TOOL_GUARD`'s `REQUIRE_APPROVAL` or `EXEMPT`, `approval_prompts` or an audit
  query, must use the registered name.
- **`[drf-mcp]` requires `djangorestframework-mcp-server>=0.53.1`**, where a
  list selector raising `Http404` is a failed call reading not found, as it is
  through `[specs]`. Below it the bridged route served it as a successful empty
  list.

## [0.68.3] — 2026-10-20

### Fixed

- **A completed run stores each message under the id its stream announced.**
  The stored copy of a finished run is pydantic-ai's dump of the run's messages,
  and the dump mints a fresh id for every message the server generated, so an
  answer streamed as one `messageId` was stored as another: anything a client
  keyed by that id lost its message on reload, and on the next turn of a session
  that was not reloaded the client posted the streamed id back, so one message
  was stored under two ids across two saves. A run that failed or was cancelled
  already stored the streamed ids. Now all three exits do: an answer takes its
  `TEXT_MESSAGE_START` id, a tool-call-only response the `parentMessageId` of its
  calls, a tool result its `TOOL_CALL_RESULT` id and forwarded reasoning its
  `REASONING_START` id. The dump is still what is stored, so reasoning
  signatures, tool outcomes and the binary strip are unchanged. A stored
  message takes a streamed id only when it holds the text that id streamed, so
  no message is ever stored under another message's id: where the stored copy
  splits or joins messages differently from the stream (text, thinking and then
  tool calls in one response; a file part between two texts; a tool that streams
  a text message of its own), or the stream announced no id at all, the message
  keeps a fresh one. The earlier turns a resumed or forked run is seeded with are
  stored from the step store's snapshot as before, and an answer an earlier run
  generated is named afresh on each save of the resumed thread.

## [0.68.2] — 2026-10-19

### Changed

- **The `[drf-mcp]` extra is floored at `djangorestframework-mcp-server>=0.53`
  (was `>=0.52`) and the `[spec-tools]` extra at
  `djangorestframework-pydantic-ai>=0.36` (was `>=0.35`), and these two floors
  move together.** The earlier builds of the pair declare no ceiling on
  `djangorestframework-services`, so a fresh install of either extra resolved
  them beside the release that makes it the DRF adapter over
  `django-service-specs`, which retires the `SPREAD_CALLER_WINS` binding and the
  `PASSTHROUGH` unknown-argument policy they still pass, and a good part of
  their own suite fails against it. The patch of each that capped
  `djangorestframework-services` below that release is the band the new floors
  leave. The pair also reads a spec's own `reads`: a `QueryParam` or `UrlKwarg`
  declared once on the spec is advertised and routed on both routes, and
  declaring it again at the mount (`query_params=` / `url_kwargs=` on the
  bridge's registrars) is deprecated. Nothing in the package changes; the
  session test of a selection the output serializer refuses now declares its
  `QueryParam` on the spec, and builds the `service_specs=` route from a
  registry, since a toolset built from a bare mapping advertises none of a
  spec's reads. The dev group moves with the extras. The
  `django-pydantic-agent` floor does not move.

## [0.68.1] — 2026-10-07

### Fixed

- **A run's `preview` in `GET runs/` is now the prompt that run answered, so two
  runs in one conversation can be told apart.** It was the first user message in
  the run's snapshot, and a snapshot holds the whole thread: an AG-UI client
  posts every earlier turn with each run, and `resume/` and `fork/` seed the
  source run's history ahead of the new turn. So every run in a conversation,
  resumed and forked ones included, was previewed with the conversation's
  opening line, and a picker built on the field could not pick a run inside a
  thread, which is the case it exists for. This has been so since the field was
  added in 0.44.0, whose entry here promised it would tell two runs apart.

  The preview is now the **newest** user prompt in the snapshot. A run continued
  past a tool approval or a deferred result posts no new user message, so it
  keeps the question it is still answering, and lineage stays `parent_run_id`'s
  to show. A newest prompt with no words in it, such as an image with no
  caption, previews as `null` rather than borrowing an earlier run's prompt.

  A file a tool opens for the model is not counted as the person's prompt,
  though pydantic-ai records it as a user message beside the tool's return: a
  run whose model read an image or a PDF with `read_attachment` is named by the
  question that asked for it, rather than previewing as `null`. Only a wordless
  user message beside a tool's return is passed over, because a run resumed
  after a tool round carries the person's new turn in that same request.

  The row's shape is unchanged, and the preview is computed when `runs/` is
  read, so runs recorded before the upgrade are named correctly too, with no
  migration.

## [0.68.0] — 2026-10-07

### Changed

- **The `[drf-mcp]` extra is floored at `djangorestframework-mcp-server>=0.52`
  (was `>=0.50`) and the `[spec-tools]` extra at
  `djangorestframework-pydantic-ai>=0.35` (was `>=0.33`), and these two floors
  move together.** A call refused for leaving out a required argument is now
  worded the same way on both routes. The server behind `drf_mcp_server=`
  answers it with ``Missing required argument(s): `pk`.``, the sentence
  `service_specs=` already wrote, where it said `Invalid arguments` and left
  the names to the field detail. The session test driving a call missing its
  row lookup through each route, for a service tool and a selector tool, now
  asserts that one sentence on both.

  **What the model is told can be reworded, and only through an object you
  built.** Both releases add an `AgentConventions` of their own, a frozen value
  with one field per sentence the transport writes for a model: the
  instructions block, a handle's description, the retry for an argument left
  out. A run gets yours through a `SpecToolset` or `SpecCapability` built with
  `conventions=` and passed as `service_specs=`, or through an `MCPServer`
  built with `conventions=` and passed as `drf_mcp_server=`. A mapping or a
  `SpecRegistry` passed as `service_specs=` gets the default wording, because
  the endpoint builds that capability itself. A test drives a run through each
  of the four and asserts whose sentence the retry carries, and
  [Configuration](https://artui.github.io/django-ag-ui/configuration/#service_specs)
  documents it.

  **More refusals stream as retries rather than as withheld failures.** Both
  releases need `djangorestframework-services` 0.56, under which a required
  parameter nothing filled, such as one a `kwargs=` provider declined, is a
  retry naming it on both routes. It was the callable's `TypeError`, which the
  default `TOOL_FAILURE` policy turned into a failed call with its text
  withheld. On the `drf_mcp_server=` route a chain step's DRF
  `ValidationError` is now a retry too, as is an argument that a service tool
  with no input serializer does not declare, which used to be dropped unread.
  A spec permission reading `view.kwargs` now sees the route the call names,
  where it saw none and denied a caller it admits.

  **A tool that could never serve a call is refused at startup** with
  `ImproperlyConfigured` naming it, rather than failing every call. On both
  routes that covers a list selector taking `page` or `limit`, a tool input
  that a `QueryParam` also names, and a `ServiceSpec` declaring a target lookup
  that dispatch never calls. On the `drf_mcp_server=` route it also covers a
  required `data` with no input serializer, a selector taking `data` or
  `serializer`, a selector's input serializer under `BUNDLE`, and a required
  positional-only parameter. Nothing this package ships or documents declares
  one. A project of yours that does will now fail when it starts.

  `uv.lock` resolves 0.52.0 and 0.35.0, and `djangorestframework-services`
  0.56.0 (were 0.50.0, 0.33.0 and 0.55.0).

- **`django-pydantic-agent` is floored at `>=0.28` (was `>=0.27`), so the
  two routes stream that refusal in the same words.** On the
  `drf_mcp_server=` route that package's bridge appended the server's field
  detail to every refusal as JSON. With the server now naming a missing
  argument in its own sentence, a call leaving out its row lookup streamed
  ``Missing required argument(s): `pk`.`` and then a detail saying the same
  thing, where `service_specs=` streams the sentence once. 0.28 leaves the
  detail off when the message already names everything in it, and keeps it
  whole otherwise, so `Invalid arguments` still carries its field detail.
  The session test above asserts that nothing follows the sentence on either
  route. `uv.lock` resolves 0.28.0 (was 0.27.0).

### Fixed

- **A thread rename whose body is nested too deeply to decode is now a 400,
  not a 500.** The `PATCH <prefix>threads/<id>/` route answers a body it cannot
  read with `400 {"error": "a non-empty 'title' is required"}`, but it caught
  only `ValueError` and `TypeError` from the decode. A body nested past what
  `json.loads` can follow raises `RecursionError`, which is neither, so it
  escaped the view as a server error. On Python 3.14 the depth that does this
  is set by the decoding thread's stack rather than a fixed counter, so the
  same body could decode on one server and fail on another. The rename now
  answers that body with the same 400 as any other unreadable one.

## [0.67.0] — 2026-10-06

### Changed

- **The pydantic-ai dependency is `pydantic-ai-slim[ui]` (was
  `pydantic-ai-slim[ag-ui]`), so an install resolves the current pydantic-ai
  rather than stopping at 2.46.** From 2.47, the `[ag-ui]` extra caps
  `ag-ui-protocol` below 1.0, and since 0.63.0 this package has required 1.0. A
  resolver satisfies both by holding pydantic-ai-slim at 2.46 and says nothing:
  the install succeeds, the suite passes, and the upstream drift job, which
  resolves everything unpinned, reported a green run on 2.46 with 2.54 already
  published. So every install of 0.63.0 through 0.66.0, and of everything built
  on this package, has run an older pydantic-ai than the one its siblings test
  against. `[ui]` brings the same starlette the adapter needs and asks nothing
  of the protocol, which this package declares itself. The floor stays at 2.37,
  where `[ui]` already exists.

  Upstream caps the protocol because its own tests assume the pre-1.0 wire.
  This endpoint has written the 1.0 wire since 0.63.0, and the checked-in
  sub-agent fixture, which the suite regenerates from the real endpoint on
  every run, comes out byte for byte the same on 2.54.

  **If your own project depends on `pydantic-ai-slim[ag-ui]` or
  `pydantic-ai[ag-ui]`, switch it to `[ui]`.** Either one brings the cap back,
  and the resolver again settles on 2.46 without a word. Once pydantic-ai#8627
  lifts the cap, `[ag-ui]` can return.

  **Upgrading django-ag-ui alone does not move an existing install.** 2.46
  still satisfies `>=2.37`, so a lockfile or an environment that already
  resolved it keeps it: `uv lock --upgrade-package django-ag-ui` adopts this
  release and leaves pydantic-ai-slim at 2.46. Upgrade it by name, together
  with pydantic-ai-harness if you use the `[harness]` or `[code-mode]` extra,
  which the cap held at 0.36 because every later harness pins a newer
  pydantic-ai-slim: `uv lock --upgrade-package pydantic-ai-slim
  --upgrade-package pydantic-ai-harness`, or `pip install -U pydantic-ai-slim
  pydantic-ai-harness`.

  `uv.lock` now resolves pydantic-ai-slim 2.54.0 and pydantic-ai-harness 0.54.0
  (were 2.42.0 and 0.31.0). The compaction tests built a stand-in for the run
  context carrying only the attributes a strategy then read; harness 0.54 reads
  the history and the run id off it as well, so they build the real
  `RunContext` now.

## [0.66.0] — 2026-10-06

### Changed

- **The `[drf-mcp]` extra is floored at `djangorestframework-mcp-server>=0.50`
  (was `>=0.49`) and the `[spec-tools]` extra at
  `djangorestframework-pydantic-ai>=0.33` (was `>=0.32`), and these two floors
  move together.** Both releases make a tool's input schema require what a call
  needs. A service tool changing one row now advertises the lookup that row is
  resolved through, typically `pk`, as a required argument; its schema used to
  be the input serializer's fields alone, so the model was never told which
  argument names the row. A selector tool's parameter with no default, which
  nothing fills, is now required too, where a selector reading one row by `pk`
  advertised it as optional. A call that left such an argument out raised the
  lookup's `TypeError` out of the tool. Under the default `TOOL_FAILURE` policy
  that made a failed call with its text withheld: the model was told the tool
  failed and not to retry, and never which argument was missing. It is now a
  retry naming the argument, and the model's next call reaches the row. Both
  releases need `djangorestframework-services` 0.55, below which listing the
  tools or building the toolset raises `TypeError`.

  **This moves text from withheld to streamed.** A retry is a
  `TOOL_CALL_RESULT` with no `outcome`, sent as it is, and `INCLUDE_DETAIL` does
  not govern it. The text names only the arguments the model left out, never a
  value it sent, and each route words it its own way:
  `Invalid arguments: {"pk": ["This field is required."]}` through
  `drf_mcp_server=`, and ``Missing required argument(s): `pk`.`` through
  `service_specs=`. The `drf_mcp_server=` route moves one more refusal the same
  way: a filter value the spec's `FilterSet` refuses was a DRF `ValidationError`
  raised out of the tool, so a withheld failure, and is now a retry quoting the
  filter, such as `Invalid arguments: {"id": ["Enter a number."]}`. The
  `service_specs=` route already retried that one. A session test drives a call
  missing its row lookup through each route, for a service tool and a selector
  tool, and asserts that route's sentence, the corrected call's result, and
  `pk` advertised as required.
- **`django-pydantic-agent` is floored at `>=0.27` (was `>=0.26`), so a
  capability passed as `capabilities=` is handed the tool's own exception.**
  Below 0.27 that package appended its failure policy after them with no
  position of its own, so the policy sat inside every capability passed here
  that does not pin itself innermost, and pydantic-ai runs error hooks
  innermost first. Each such capability was handed the policy's redacted
  `ToolFailed` in place of what the tool raised, so a step recorder recorded
  the copy, and a capability that recovers by returning a value recovered from
  the copy while the policy logged a failure the run had recovered from. 0.27
  pins the policy outermost, so it converts last and the model is still
  answered with the same failed result. A test passes a capability that
  records the failure it is handed, and fails on 0.26. The step persistence a
  `step_store=` attaches to each run was never affected, because its error
  hook runs before the agent's: a second test holds that its ledger records
  the tool's exception, so a later reordering cannot quietly hand it the copy.
  0.27 also raises that package's own `[drf-mcp]` and `[spec-tools]` extras
  onto the bands above.

  **It also changes what an `audit_logger=` receives.** Audit is pinned
  innermost from 0.27, so a record describes the tool's own execution, and a
  call that never runs the tool has no record. A tool that defers itself, by
  raising `ApprovalRequired` or `CallDeferred`, used to be recorded as a
  failure reading `ApprovalRequired: `; it is now recorded once it is resumed
  and runs, and a call deferred to external execution is not recorded at all.
  A call `TOOL_GUARD` holds for approval was never recorded before it ran. The
  `django_pydantic_agent.failure` logger now hears only about the failures the
  policy converts, so a call a passed capability recovered or answered for is
  no longer logged there. The configuration and tool-approval pages said audit
  pins itself outermost and that the full exception reaches both sinks either
  way; both now say what 0.27 does.

## [0.65.0] — 2026-09-24

### Changed

- **The `[drf-mcp]` extra is floored at `djangorestframework-mcp-server>=0.49`
  (was `>=0.48`) and the `[spec-tools]` extra at
  `djangorestframework-pydantic-ai>=0.32` (was `>=0.31`), and these two floors
  move together.** Both releases fix the same failure on their own route: a
  read-shaping `QueryParam` value the output serializer refuses while rendering,
  most often a selection written against a paged tool's envelope, was an
  unhandled exception out of the tool. Under the default `TOOL_FAILURE` policy
  that made it a failed call with its text withheld, so the model was told the
  tool failed but not why and could not correct the selection. It is now a retry
  naming the argument and quoting the serializer, and the model's next call gets
  the page.

  **This moves the serializer's text from withheld to streamed.** A retry is a
  `TOOL_CALL_RESULT` with no `outcome`, sent as it is, and `INCLUDE_DETAIL` does
  not govern it. The text is a DRF `ValidationError` message, the same kind
  every argument-validation retry already streams, and it is produced only for a
  value the model sent; anything else a serializer raises is still a failure the
  policy withholds. A session test drives a refused selection through each
  route and asserts the same sentence on both.
- **`django-pydantic-agent` is floored at `>=0.26` (was `>=0.25`).** That
  release changes no code; it raises its own `[drf-mcp]` and `[spec-tools]`
  extras onto the bands above, so the package behind the `drf_mcp_server=`
  bridge no longer advertises the ones this package's extras rule out.

## [0.64.0] — 2026-09-23

### Fixed

- **A stored thread now keeps each tool call's outcome, so a denied or failed
  call no longer replays as done.** The live `TOOL_CALL_RESULT` has carried the
  outcome since 0.63.0, but the persisted thread was written by pydantic-ai's
  dump, which keeps it only on `error` and the opaque `encryptedValue`. A web
  component given `data-threads-url` replays the server's copy on reload, found
  no outcome there, and marked a call the user had just refused as done. All
  three routes a run is stored by now write the outcome on the carriers the
  stream uses, `metadata.outcome` and the top-level `outcome`: the completed
  run's dump, a resumed run's server-loaded history, and the transcript a
  failed or cancelled run is saved from, which lost it the same way.
  Pydantic-ai's own carriers stay as they were, so a run resumed from the
  thread still tells the model the call was refused. A successful call is
  stored with no outcome, as before.

  `OutcomeAGUIAdapter.dump_messages` is where this happens, beside the stream
  stamp it mirrors, and `stamp_outcome` now accepts a `ToolMessage` as well as
  a `ToolCallResultEvent`. A provider-executed tool's return is not matched,
  because its dumped id is rewritten, and no model pydantic-ai ships reports
  one as anything but a success. Threads stored before this release are not
  rewritten: a call refused in one of them still reloads as done.

## [0.63.0] — 2026-09-22

### Added

- **A tool call's outcome now also rides `TOOL_CALL_RESULT` at
  `metadata.outcome`, and attachment refs are read from a user message's
  `metadata.attachments`.** Both keys used to travel only as fields AG-UI does
  not declare, and `@ag-ui/client` 1.0 strips every undeclared key: from each
  inbound event after parsing (`outcome`), and from the outgoing run input
  (`attachments`). `metadata` is the slot 1.0 declares on events and messages,
  and it carries both intact. The web component's adoption of AG-UI 1.0 reads
  and sends only these metadata keys, so it needs this release to mark a failed
  or denied tool call and to give the model a manifest of the files a user
  attached.

  The outcome is merged into any `metadata` a result event already carries,
  under exactly the condition the top-level key is written, and a successful
  call still writes neither. The stamp is `stamp_outcome` in
  `django_ag_ui.agent.stamp_outcome`, so a fixture recorder can produce the
  bytes this server writes rather than a copy of them.

  Nothing an earlier web component relies on changes. The top-level `outcome`
  is still written, because every release up to 0.40 runs `@ag-ui/client` 0.x
  and reads nothing else. A top-level `attachments` array is still read
  whenever a message's `metadata` has no `attachments` key, which is what those
  releases send. When both are present `metadata` wins, and a
  malformed value there degrades to no refs for that message, as a malformed
  top-level one always has, rather than falling back. A stored thread keeps
  refs on either carrier, so a thread written by one web component reloads with
  its attachments in the other.

### Changed

- **Floored at `ag-ui-protocol>=1.0` (was `>=0.1.21`), the protocol's first
  stable release.** The old window already admitted it, so a fresh install of
  any earlier release of this package has resolved 1.0 since it was published.
  What reaches a browser is unchanged but for one field. A recorded run through
  tool calls, a retry, and one delegation that succeeds and one that fails
  encodes byte for byte as it did under 0.1.22, except that
  `TEXT_MESSAGE_START` no longer carries `"role": "assistant"`: 1.0 made the
  role optional with no default, and optional fields with no value are left
  off the wire. Every client already reads an absent role as the assistant, and
  the web component's pinned `@ag-ui/core` parses each event of the
  regenerated sub-agent fixture and restores it, which was checked rather than
  assumed. A chart delta encodes to the same bytes.

  The floor is load-bearing rather than tidy. That fixture is generated from
  this endpoint and differs on either side of 1.0, and so does the event
  catalogue, so a window spanning both would leave each true of only one end.

- **`REASONING_EVENT_TYPES` no longer looks for a `THINKING_*` event.** 1.0
  removed that deprecated family, which the pydantic-ai adapter had already
  stopped emitting at every protocol version this package supported, so the
  set holds the same seven `REASONING_*` events it held before.

- **`strip_binary_content` no longer handles the flat `binary` input part.**
  1.0 retired it, so a message that validates cannot carry one. A part with a
  provider `file` source, which 1.0 added, is a reference and is kept, as a
  `url` source always was.

## [0.62.0] — 2026-09-21

### Changed

- **Floored at `django-pydantic-agent>=0.25` (was `>=0.24`), the release that
  keeps a bridged agent's tools in step with the registry while a session
  runs.** Its `DRFMCPToolset` used to list a drf-mcp registry once per run and
  memoise the result, so a tool an operation-scope condition refused when the
  run started stayed missing for the whole run, and one that closed mid-run
  stayed on offer until a call was refused. From 0.25 the bridge builds every
  tool definition once and asks only availability on each model step.

  It also names what is missing. Each tool an unmet condition left out is listed
  in that step's instructions with the condition's own `reason`, in the wording
  the `[spec-tools]` route already used. In a browser that is the difference
  between a user hearing why an operation cannot run right now and hearing
  whatever the model infers from a tool's absence.

  No code here changed: this package constructs `DRFMCPToolset` and hands it to
  the agent, so the behaviour arrives with the floor.

- **The `[drf-mcp]` extra is floored at
  `djangorestframework-mcp-server>=0.48` (was `>=0.46`) and the `[spec-tools]`
  extra at `djangorestframework-pydantic-ai>=0.31` (was `>=0.30`), and these
  two move together as they did last release.** drf-mcp 0.48 is what the bridge
  above is built on: a server answers in process which tools a listing leaves
  out and why (`unavailable_tools` / `aunavailable_tools`) and, on request,
  lists every tool the caller may see whether or not a condition refuses it
  (`include_unavailable`). The second exists because a bridge that memoises
  definitions from a filtered listing has no definition for a tool that becomes
  available later. Neither is a wire change.

  pydantic-ai 0.31 is the other half of the pair, naming each operation an unmet
  condition left out, with its reason, on the `service_specs=` route. Raising
  one alone is what the pairing prevents, for the reason it always has here: a
  browser transcript is one stream whichever route a tool arrived by, so a
  session that explains a missing tool on one route and stays silent on the
  other reads as a defect in the rule rather than in the versions installed.

## [0.61.0] — 2026-09-18

### Added

- **The SSE response carries a heartbeat, so an idle-timeout proxy no longer
  cuts off a run that is still thinking.** A run writes nothing while the model
  thinks or a slow tool call runs, and every proxy on the path counts that
  silence: an AWS Application Load Balancer's `idle_timeout` and nginx's
  `proxy_read_timeout` both default to 60 seconds. Past that the connection is
  closed mid-run and the answer never arrives. Raising the balancer's timeout
  works but has the wrong scope, since it is an attribute of the balancer rather
  than of the route, and the balancer is only one of the proxies between a server
  and a browser.

  When the stream has been silent for `HEARTBEAT_SECONDS` (default `15.0`), the
  response gets an SSE comment, `: django-ag-ui heartbeat`. The event-stream
  specification ignores a line starting with a colon, so no conformant client
  dispatches it and no client needs changing. The clock restarts on every real
  frame, so a busy stream is never padded. `0` turns it off and removes the
  wrapper from the stream entirely. At 15 seconds, three beats in a row can be
  lost to a blocked event loop before a 60-second timeout is reached, and a
  silent ten-minute run costs 40 frames of 26 bytes.

  A new test serves a stalled run through uvicorn and reads the socket as bytes
  arrive. At a 0.1-second interval the longest silence across a one-second stall
  is about one interval; with the heartbeat off the same harness sees the whole
  stall. `uvicorn` joins the dev dependency group for it.

### Changed

- **The `[drf-mcp]` extra is floored at `djangorestframework-mcp-server>=0.46`
  (was `>=0.45`) and the `[spec-tools]` extra at
  `djangorestframework-pydantic-ai>=0.30` (was `>=0.29`), and these two move
  together.** Both siblings reversed the same refusal in the same release: a
  `ServiceSpec` declaring `many=True` is now a tool taking its list under one
  named argument, `items` unless the spec names another, where the registry and
  the toolset each used to refuse it when they were built.

  The practical effect here is that a `drf_mcp_server=` registry or a
  `service_specs=` list carrying a bulk spec now offers a tool, and its result
  streams to the browser as a list. Previously `service_specs=` raised
  `ImproperlyConfigured` at build and `drf_mcp_server=` simply listed nothing for
  the spec, which is the shape both pin comments described.

  Raising one floor alone is what the pairing prevents. This package is where
  that would surface, because a browser transcript is one stream whichever route
  a tool arrived by, so a spec that is a working tool on one route and an
  `ImproperlyConfigured` on the other reads as a defect in the spec rather than
  in the versions installed.

- **Floored at `django-pydantic-agent>=0.24` (was `>=0.23`), which buys no
  behaviour and is stated anyway.** 0.24 changes no code in that package; it
  raises its own `[drf-mcp]` and `[spec-tools]` extras onto the bands this
  package now declares. Without it the bridge's own backing package still
  advertises the band in which a bulk spec is refused, while this package's extra
  says it is offered, and the resolver quietly taking the stricter of the two is
  not the same as the claim being stated. This is the reason the 0.21 floor was
  taken, and the pin's comment says so.

- **Both extras floor `djangorestframework-services` at 0.53.0 in turn, and that
  floor is hard.** Every service dispatch on either route passes
  `many_as_argument`, which first exists there, so below it a tool call raises
  `TypeError` rather than failing to resolve -- the package imports fine and dies
  at the call.

### Fixed

- **A client that disconnects while sub-agent progress is streaming now stops
  the delegation.** Sub-agent progress is written while the provider's stream is
  still running, so a disconnect that arrived as `aclose()` right after such a
  frame found that stream "already running": closing it raised, the error was
  logged, and the delegated run carried on until garbage collection reached it.
  The disconnect guard now closes the stages that write while upstream is
  blocked, outermost first, before it closes the provider's stream. The
  heartbeat is the second such stage, and without this fix it would have hit the
  same failure on every run that stayed silent longer than one interval.

## [0.60.0] — 2026-09-17

### Changed

- **`django-pydantic-agent` is floored at `>=0.23` (was `>=0.21`), and a tool
  bridged from `drf_mcp_server=` that the server refuses now reaches the browser
  marked failed.** The bridge is django-pydantic-agent's, and below 0.23 it
  returned a refused or failed drf-mcp call as `{"error": ...}`, the tool's
  value, which pydantic-ai records as a success. `TOOL_CALL_RESULT` therefore
  carried no `outcome` for a call the server refused, and a client rendered it as
  a completed one. 0.23 raises `ToolFailed` with the server's sentence, so the
  result carries `"outcome": "failed"`, as a `service_specs=` tool's has since
  the `[spec-tools]` floor reached 0.25. A test drives a refused bridged tool
  through a whole session and holds the floor.

- **The `[drf-mcp]` extra is floored at `djangorestframework-mcp-server>=0.45`
  (was `>=0.37`).** `drf_mcp_server=` reaches the agent through
  django-pydantic-agent's in-process bridge. Below 0.44, once that server's specs
  declared drf-services affordances, a chain tool ran a step whose service's own
  affordances refuse it and reported success, and the `outputSchema` handed to
  the model as its return schema left out the `affordances` object each rendered
  item carries. 0.45 serves a refusal's `code`, which the bridge appends to the
  failed call's text, and resolves a chain tool's `RETRIEVE` step to its row
  before the object-level permission judges it: below it a selector returning a
  queryset skipped that check, and a chain step rendered without an output
  serializer answered with the text of the row the rule refuses. It also refuses
  a `many=True` service spec at registration. 0.45 floors
  `djangorestframework-services` at 0.52.1 in turn.

- **The `[spec-tools]` extra is floored at `djangorestframework-pydantic-ai>=0.29`
  (was `>=0.27`).** Below 0.28, a `service_specs=` tool advertised a return schema
  without the `affordances` object drf-services renders into each item of a spec
  declaring them, so the model read a key the schema said did not exist. 0.29
  ends a refused call's text with the rule's code, worded as the `[drf-mcp]`
  route words the same refusal, returns `None` where a tool finds nothing rather
  than a row of empty fields, and refuses a `many=True` service spec when the
  toolset is built, so `service_specs=` carrying one raises
  `ImproperlyConfigured`. 0.29 floors `djangorestframework-services` at 0.52.1
  in turn.

  Both dev-group pins move with their extras (the `djangorestframework-pydantic-ai`
  one had stayed at `>=0.24` through the extra's last three raises), and `uv.lock`
  now resolves `django-pydantic-agent` 0.23.0, `djangorestframework-services`
  0.52.1, `djangorestframework-mcp-server` 0.45.0 and
  `djangorestframework-pydantic-ai` 0.29.0.

- **The installation page no longer names a `[drf-mcp]` floor**, which had read
  `djangorestframework-mcp-server>=0.6.1` for many releases; it points at the
  floor `pyproject.toml` declares instead.

## [0.59.0] — 2026-09-14

### Changed

- **The `pydantic-ai-slim[ag-ui]` floor is now `>=2.37`, and it buys a wire in
  which every `TOOL_CALL_START` names a message the stream announced.** A
  response whose first part is a tool call has no text to open its assistant
  message with. Below 2.37 the `parentMessageId` was emitted anyway and named a
  message no event in the stream carried -- a client could only answer by
  minting an id of its own, which then matches nothing in the history echoed
  back, so a replayed conversation cannot be told apart from new input. From
  2.37 an empty text message is opened and closed there instead.

  The checked-in wire fixture gained those two envelopes, which is why this is a
  floor rather than a lock bump: the fixture is generated by driving the real
  endpoint, the browser lane in another repository builds against it, and below
  2.37 it regenerates differently. Stated as a floor because a resolution that
  predates it produces a file this repository's own gate rejects.

  A new case asserts the property rather than leaving it to the byte
  comparison -- that test says the wire moved, this one says which way. It
  fails against the fixture as it stood before the bump, where both tool calls
  named messages nothing announced.

  Consumers rendering this stream should know that an empty text message can
  arrive, and that it is a declaration rather than an answer:
  `@artooi/ag-ui-web-component` drew a bubble for one until it was taught
  not to.


## [0.58.0] — 2026-09-06

### Changed

- **The `[spec-tools]` floor is `djangorestframework-pydantic-ai>=0.27`**, and
  unlike the two floors before it this one is about production rather than about
  a consumer's tests. A spec dispatch runs on asgiref's process-wide shared
  thread; Django closes connections per *request*, on the *request's* thread, and
  `django.db.connections` is thread-local — so `request_finished` never reaches
  the connection the dispatch opened.

  That applies here even though every AG-UI call arrives over HTTP. The request
  finishing closes the request thread's connection and nothing else, so a
  long-lived server accumulates an open connection on the shared thread and keeps
  it. 0.27 releases what a dispatch opened and leaves alone what it did not,
  which is the part that makes it safe when asgiref routes back onto a caller's
  own thread mid-transaction.

  **The `[drf-mcp]` floor deliberately does not move.** 0.41 is published and
  nothing in it is load-bearing here — its work is the OAuth surface this package
  never reaches through the in-process bridge — so raising it would narrow what a
  consumer may resolve in exchange for nothing. Recorded rather than skipped.

### Documentation

- **The last step of standing this stack up was the one step nobody could
  rehearse.** Configuration errors surface one HTTP request at a time — the
  mount, the auth gate, the CSRF answer, the request body, the tool registry,
  then the model — and the model is where a genuine provider credential is
  finally required. So a consumer waiting on an API key could not find out
  whether anything *else* was wired until the key arrived, which is the worst
  moment to be discovering a misspelled settings key.

  `DJANGO_AG_UI["MODEL"] = "test"` already answered this and was documented
  nowhere: Pydantic-AI's `infer_model` maps that one string to its own
  `TestModel` before it parses a provider prefix, and `_resolve_model_value`
  passes a model string through untouched, so the endpoint mounts, gates,
  parses, runs its tools and streams `RUN_STARTED` through `RUN_FINISHED` with
  no API key, no provider extra and no provider account. Configuration now has
  a section on it, saying what a green rehearsal is evidence for (routing, the
  auth gate, CSRF, the `RunAgentInput` parse, the settings read itself, the tool
  registry, the SSE encoding and whether the server is really ASGI) and what it
  is not (a valid key, an installed provider extra, a reachable provider, or
  anything at all about a real model's answers). The quickstart and the
  installation page point at it from the two places a keyless reader is
  actually stopped.

  The one caveat is documented with it, because it is not inferable: `TestModel`
  defaults to calling **every** registered tool with synthesised arguments,
  ignoring the user's message, destructive tools included — so a rehearsal wants
  a scratch database. Nothing in the package changed; the behaviour is pinned by
  new tests that drive the recipe as written, through a real `path()` mount and
  the settings path rather than the `model=TestModel()` constructor override the
  rest of the suite uses.

## [0.57.0] — 2026-09-05

### Fixed

- **`FORWARD_REASONING` was documented as safe by default, and it is not.** Both
  the field's docstring and its configuration page said reasoning events were
  "only emitted if a thinking budget is enabled via `model_settings`", which
  reads as a guarantee that an operator who configures nothing cannot stream a
  model's chain-of-thought to a browser. That is false for a whole class of
  providers, and this package is the last hop before the browser.

  The nearest counterexample is this package itself: a failed tool call emits a
  `REASONING_ENCRYPTED_VALUE` on **any** model, including one that cannot think,
  because that is where Pydantic-AI carries a non-success outcome. Its payload
  is neither encrypted nor reasoning, and since 0.56.0 it is redundant with the
  `outcome` on the preceding `TOOL_CALL_RESULT`. It is still forwarded, because
  the event is upstream's and its general form carries provider continuity data;
  the bundled web component ignores it, but a client treating the `REASONING_*`
  family generically will not.

  The models supply the other half. Pydantic-AI's OpenAI-compatible chat path
  builds a `ThinkingPart` out of whatever the provider returned in `reasoning`
  or `reasoning_content`, consulting no setting to do it, and its DeepSeek
  profile marks `deepseek-reasoner` with `thinking_always_enabled` because that
  model has no off switch. Point `MODEL` at one of those, leave `MODEL_SETTINGS`
  empty, and the default `FORWARD_REASONING = True` forwards the raw reasoning
  verbatim.

  No behaviour changed — the default is deliberate and stays — but the sentence
  that talked an operator out of checking is gone, replaced by a warning
  admonition that names both causes and says what a chain-of-thought actually
  contains. The suite already contained a test that streams a `ThinkingPart`
  through an unconfigured session and asserts the events arrive; it had sat
  beside the docstring it disproves since the feature landed. Two tests now pin
  the claim deliberately, one of them reading the emitted event off the wire.

### Changed

- **The `[spec-tools]` extra is floored on `djangorestframework-pydantic-ai>=0.26`**,
  the release that ships a streaming test double. Nothing here imports it; the
  floor is stated for the consumer's suite rather than for this package's
  runtime. 0.25's double could serve only a non-streamed request and this
  transport always streams, so a consumer wanting to assert what its browser
  receives for a failed tool call — precisely what 0.25 made expressible — got a
  run that died before the toolset was reached, surfaced through this package's
  own redaction as "The run failed", naming nothing.

## [0.56.0] — 2026-09-05

### Added

- **`TOOL_CALL_RESULT` now says whether the call succeeded**, as an optional
  `outcome` field carrying pydantic-ai's own `ToolReturnPart.outcome` —
  `"failed"`, `"denied"` or `"interrupted"`. **Absent means success**, so every
  existing client is unaffected and no version negotiation is needed.

  AG-UI's `TOOL_CALL_RESULT` carries a `content` string and nothing else, so a
  tool call that failed was byte-identical on the wire to one that succeeded and
  every client rendered both as a completed call. Pydantic-AI knew the
  difference the whole time and had nowhere in the event to put it.

  Upstream does carry the outcome, on a `REASONING_ENCRYPTED_VALUE` event
  following the result — the only standard event whose reducer can attach
  continuity data to a `ToolMessage`. That carrier could not serve here: it is
  namespaced, opaque and documented as reasoning continuity rather than as a
  rendering signal, it only exists from `ag-ui-protocol` 0.1.13, and this
  package's own `FORWARD_REASONING = False` filter drops every `REASONING_*`
  event — so the deployment most likely to want a failure marked is the one that
  could not see it.

  The field is additive because AG-UI's event models allow extras (the Python
  `ag_ui.core` models are `extra="allow"`; the TypeScript zod schemas are
  `passthrough`), so an unknown key survives parsing instead of being stripped or
  raising.

  The value is forwarded verbatim rather than mapped onto a vocabulary of our
  own, so nothing here has to be revised when pydantic-ai adds a fifth. The
  rendering contract clients are given is that an unrecognised value — including
  `"interrupted"` — is treated as success, which is the same rule as an absent
  one.

  Wired by `OutcomeAGUIAdapter`, which `AgentSession` builds in place of the
  stock `AGUIAdapter`. It overrides `build_event_stream`, the adapter's own seam,
  rather than wrapping the event stream the way this package's other stream
  additions do: by the time a wrapper sees the events the `ToolReturnPart` is
  gone, and the only things left to correlate on are the content string (the
  guessing this exists to remove) and a `tool_call_id` that a native tool return
  rewrites. All three handlers that emit a `TOOL_CALL_RESULT` are covered — a
  function tool's result, an output tool's result, and a provider-executed tool's
  return.

### Changed

- **The `[spec-tools]` extra is floored on `djangorestframework-pydantic-ai>=0.25`**,
  the release that raises `ToolFailed` for a terminal failure instead of
  returning `{"error": ...}`. That floor is what the outcome forwarding above
  needs underneath it to be truthful: below 0.25 a spec tool's conflict or
  missing row is an ordinary return, which pydantic-ai marks
  `outcome="success"`, so this package would faithfully forward `success` for a
  call that failed. That is worse than the silence it replaces, because a client
  would be reading a field and believing it.

## [0.55.0] — 2026-09-05

### Changed

- **An endpoint with no model is refused when it is built, not on the first
  request.** Since the URLConf is what constructs a view, that is a refusal at
  startup and `manage.py check` reaches it.

  This is the last collaborator to escape a rule the package already applies to
  every other one. A dotted path handed to `audit_logger` has been refused at
  construction since 0.19.0 for settings, and later for constructor arguments,
  and the reason recorded there is this one exactly: *a string reached the
  endpoint the argument configures and failed there, one request later.*
  `model` was missed because the mechanism those checks use is "this must not be
  a string" -- and a model legitimately is one, so the only setting whose value
  is a string is the one the string rule could not cover.

  The old timing was inherited rather than chosen. Before 0.32.0 the agent was
  built per request and the build took the request, so the error could not have
  happened earlier; when 0.32.0 removed the request dependency and memoised the
  build, the timing stayed and a test was added pinning it as *"the error keeps
  the timing it always had"*.

  **Only the model check moved. The build stays lazy, and the two are
  separable.** Constructing the agent resolves the provider, which reads the API
  key from the environment, so an eager build would refuse `manage.py migrate`
  on a machine with no key -- and a key can legitimately arrive after boot.
  Reading the model touches neither a provider nor a credential.

  A missing provider package and a missing API key therefore still surface on
  the first run, deliberately.

  `model_for_request=` and `agent_factory=` are exempt. The first is at least
  intended to supply a model and the second takes full control of construction,
  and a check that refuses a configuration which might work is worse than one
  that misses a case.

  **Breaking for a deployment that was already broken**: a project with no model
  configured now fails at startup rather than on its first agent request. It had
  no working agent either way.

## [0.54.0] — 2026-08-31

### Changed

- **A delegation now opens and closes on the protocol's own events.**
  `SUBAGENT_STARTED` / `SUBAGENT_FINISHED` / `SUBAGENT_ERROR` replace the
  `started` / `finished` / `failed` phases of the `ag_ui.subagent` `CUSTOM`
  channel. A client that speaks AG-UI understands a delegation's lifetime
  without knowing anything about this package; the opening event carries the
  parent's `delegate_task` tool call id as `parentToolCallId`, which is the
  protocol's own field for the "agents as tools" shape and the same value the
  `CUSTOM` steps carry as `delegationId`.

  **Breaking for a client that reads the `CUSTOM` channel.** `phase` is now
  `tool_call` or `tool_result` only, and `tool` is present on every one of them.
  A client that matched on `started` / `finished` / `failed` sees a delegation
  that never opens; read the three protocol events instead.

  The child's individual tool calls deliberately did **not** move. The protocol
  would have those be ordinary `TOOL_CALL_*` events tagged with `subagentRunId`,
  and `@ag-ui/client` materialises those into the persisted message list and
  replays them on every thread restore — which would redraw a finished run's
  progress as live. That is the property the `CUSTOM` carrier was chosen for,
  and the three lifecycle events keep it because the client dispatches them to
  callbacks without ever pushing them into `agent.messages`.

### Fixed

- **A cancelled delegation now closes instead of being left open.** Cancellation
  used to announce nothing, on the reasoning that a cancelled run is a client
  that has gone away. That holds for a cancelled *run*, but a single tool call
  can be cancelled while the run continues — and `@ag-ui/client` refuses
  `RUN_FINISHED` while any delegation is still open, so the silence would have
  taken down the run it was trying not to disturb.

### Changed (dependencies)

- **Floored at `ag-ui-protocol>=0.1.21`**, raised from `>=0.1.19`, for the three
  `SUBAGENT_*` events above — imported at module level, so this is a hard floor
  rather than a preference. 0.1.21 is also the release that stopped serialising
  unset optional fields as JSON `null`, which matters here rather than
  incidentally: `@ag-ui/client` refuses several of these events' optional fields
  as an explicit `null`, so the floor that introduces the events is the floor
  that makes them serialise the way their reader demands. The bump brings
  `TokenUsage` on `RUN_FINISHED` / `RUN_ERROR` (0.1.20) along with it, unused so
  far.

  The canonical AG-UI event set asserted by `tests/test_ag_ui_event_contract.py`
  moves from 33 to 36 in step, as does its twin in the web component's suite.

## [0.53.0] — 2026-08-30

### Added

- **Floored at `django-pydantic-agent>=0.21`.** 0.21 is the first release whose
  own spec extras floor `drf-services` at 0.49. This package states that
  constraint in its own extras as well, so a resolver takes the stricter of the
  two regardless — the floor is here so the claim does not rest on that, and so a
  reader is not left working out which sibling carries it.

- **Both spec-facing extras floored at the releases that carry
  `drf-services>=0.49`** — `[drf-mcp]` at `>=0.37`, `[spec-tools]` at `>=0.24`.
  0.49 is where a self-referential serializer stopped crashing schema generation,
  and both paths here reach it: a tool catalog is built by walking every spec's
  schema, and `service_specs=` builds a `SpecToolset` whose tool definitions are
  schemas. This package declares no direct `drf-services` dependency, so the
  extras are the only place that constraint can be stated. Verified rather than
  assumed: `--resolution lowest-direct` now pulls `drf-services` 0.49.0
  transitively through both.

- **Every `CUSTOM` event this package builds now carries a `timestamp`.** It was
  the only event type in the stream without one — pydantic-ai's adapter stamps
  everything it emits, and the two events built here did not, so a consumer
  reading the raw stream could not time a delegation. Found by the browser half
  of this change reading the fixture rather than the prose.

  **Both emitters, not one.** `resource_invalidation` had the same gap; stamping
  only the new channel would have traded an asymmetry against the adapter for an
  asymmetry inside this package. Additive and optional in the AG-UI envelope, so
  nothing that reads these events breaks.

  Not a clock for a browser to measure elapsed time with — a client's own clock
  has no skew against itself and this one does. It is here so a logged stream
  reads consistently.

- **`SubAgentObserver` — a delegated sub-agent's work reaches the browser while
  it is happening.** A child agent runs to completion inside one `delegate_task`
  tool call, and a tool call emits nothing between its arguments and its result.
  So a parent that hands a long task to a sub-agent shows a tool card that sits
  there — for a minute, for five — and a working run is indistinguishable from a
  wedged one. The harness half of this already existed (`SubAgents` accepts an
  `event_stream_handler`); nothing routed those events onto the SSE stream.

  ```python
  capabilities = [SubAgentObserver(SubAgents(agents=[...], agent_folders=None))]
  ```

  Opt-in by construction, with no setting behind the wrapping. What reaches the
  client is a stream of `CUSTOM` events named `ag_ui.subagent`, each carrying a
  `delegationId`, the sub-agent's name, a `phase` (`started`, `tool_call`,
  `tool_result`, `finished`, `failed`), a rendered `status` line, and — on the
  two tool phases — the child's tool call and whether it landed.

  **The key is the parent's own `delegate_task` tool call id**, not the child's
  run id. The client has already drawn a card for that id off `TOOL_CALL_START`;
  keying on it makes this an augmentation of that card rather than a second row
  beside it, and the child's run id names something the client has never heard
  of. `tests/fixtures/subagent_progress_stream.json` is a full recorded run,
  generated by `scripts/generate_subagent_fixture.py` driving the real endpoint
  and regenerated by the suite on every run, so a client can be built against
  what the server writes rather than against a hand-typed sample.

  **`CUSTOM` rather than `ACTIVITY_SNAPSHOT`, and the difference is lifetime.**
  An activity is materialised into a `role: "activity"` message, persisted with
  the transcript and replayed on every thread restore. That is right for a chart,
  which is content. Replayed progress is a lie: a run that finished last week
  would redraw "calling search_docs" on every reload. Shared state is out for a
  third reason — it round-trips into the next `RunAgentInput`, so progress placed
  there would be echoed back to the model as though it were something the model
  had said.

  **A `failed` event names the sub-agent and stops.** An exception's own words
  are written for an operator, which is the reasoning `TOOL_FAILURE`'s
  `INCLUDE_DETAIL` already applies to `RUN_ERROR`; nothing is lost, because what
  the *model* was told travels the ordinary `TOOL_CALL_RESULT` on the card this
  progress belongs to.

  **Interleaving it live cost more than draining a list, and the cost was the
  point.** The two sibling injectors drain between upstream events, which is
  enough for a compaction or an invalidation — another event always follows
  shortly. Here the AG-UI stream is silent from the delegate call's
  `TOOL_CALL_END` to its `TOOL_CALL_RESULT`, so the same approach would have
  delivered a five-minute delegation's whole progress in one burst *after* it
  finished, which restates the stall rather than fixing it. Upstream is
  therefore pumped by one long-lived task and raced against the announcement
  queue. One task rather than one per event, because a task runs in a *copy* of
  the context and the sibling injectors set and reset their sinks inside that
  chain; and the pump is kept in lockstep with the consumer, which preserves the
  client's backpressure and is also what keeps the interleaving true — a pump
  even one event ahead would let a delegation's start overtake the tool call
  that started it.

- **`chart_points_delta(..., spec=)` — the caller declares the shape, and the
  wrong-length delta finally raises.** The helper's own docstring conceded this
  failure in full and could not do anything about it: a delta carries a
  `chart_id`, and an id is a name rather than a shape, so a patch built from the
  wrong number of points applied cleanly in the browser and then left a spec the
  client refuses to redraw. The user sees the *previous* numbers, which reads as
  a chart that is up to date rather than one that failed, and the chart is gone
  entirely on the next reload. Nothing was reported on either side, because
  there is no channel for the client to report on.

  ```python
  chart_points_delta("throughput", points=(14, 21, 11, 26, 20), spec=revised)
  ```

  Passing the `ChartSpec` the chart on screen was drawn from turns both halves
  of that silence into a `ValueError` at construction, next to the code that
  made the mistake -- the posture `ChartSpec.validate` and `validate_point`
  already take, and their wording too: an error here says what the client would
  do, because what the client does is nothing.

  **An expected point count was the cheaper argument and the wrong one.** It is
  derived from the spec (`len(spec.labels)`), and deriving it by hand is the
  same step that goes wrong in the first place -- a caller who miscounts the
  points miscounts the count as well, and the guard then agrees with the
  mistake. It also sees only half the problem: `series` is an *index into*
  `spec.series`, so only the spec can say that index 2 is past the end, which is
  the other quiet failure the docstring named. And the spec costs the caller
  nothing they do not already hold, since a delta requires a snapshot to have
  gone first and the spec is what that snapshot was built from -- keeping it is
  the same act as keeping the `chart_id`.

  **Optional, and unchanged without it.** The helper is stateless by design and
  a delta sent from somewhere the spec is no longer in hand is a legitimate
  call, not a mistake, so the guard is a declaration the caller opts into rather
  than a new requirement. The spec is read and never sent; the patch on the wire
  is byte-for-byte what it was.

### Documentation

- **`ThreadActivitySource` now says why it takes snapshots and not deltas:
  materialise, do not replay.** Asked to widen `ThreadActivity.event` so a chart
  updated by `chart_points_delta` could be replayed on restore, and declined --
  but the reasoning was nowhere in the docs, which left the narrow type looking
  like an oversight.

  The hook is implemented by the *project*, and its own docstring already says
  why: the project holds the data, because it charted it. A project that pushed
  a snapshot and then deltas holds the current numbers -- it computed them, that
  is where the deltas came from -- so restoring current state is a fresh
  `chart_activity` built from those numbers, a constructor call. Accepting
  deltas would instead ask every implementation for an ordered event log, a
  replay on every thread load, and an answer for what a resumed run does with a
  half-applied patch, in order to arrive at a value that was already in a
  variable. The type is unchanged.

## [0.52.0] — 2026-08-29

### Documentation

- **A per-user memory page.** `pydantic-ai-harness` ships a complete memory
  capability and `capabilities=` already carries it, so this is a recipe rather
  than a feature — no new setting, no new code. It leads with the precondition
  instead of burying it: **`TOOL_GUARD` should be on before memory is.** Memory
  is durable, model-written and replayed into every later run, so a note that
  reads as an instruction keeps working indefinitely; the guard is what stops one
  reaching a destructive tool unattended. Each setting is defensible alone and
  they are only wrong together.

  It also records why the namespace resolver reads `ctx.deps.user` and not a
  request — `capabilities=` is resolved once at construction, so nothing
  request-shaped can be closed over in it — and why a memory-management UI stays
  the host app's, while insisting that memory not be switched on without one.

- **Preferences, on the same page, as the thing memory is not.** They differ on
  *who reads them*: memory is read by the model as prompt text it wrote itself,
  a preference is read by the server to shape the run through a slot the operator
  wrote. Shipped as a recipe over `model_for_request` / `instructions_for_request`
  — default model, tone and language all fall out of the two hooks that already
  exist. No model ships here and none should: nothing this package owns would
  read the table, and the schema would be guessing at a product's taxonomy.

  The one preference with no path is per-user reasoning disclosure, and the
  refusal is recorded as a decision rather than left as an omission.

### Changed

- **The `django-pydantic-agent` floor moves to `>=0.20`**, earned by the memory
  page rather than by anything this package imports: the recipe needs
  `memory_namespace_for_user` and `DefaultMemoryStore`, and neither exists below
  it. A documentation-earned floor is the weaker kind, and worth naming as such
  -- nothing here breaks at 0.19 -- but a shipped page that a valid install
  cannot follow is drift of exactly the sort `check_docs_snippets.py` exists to
  refuse, and it resolves those imports against the *installed* package.

### Fixed

- **Two extras comments told readers to attach through settings keys that
  raise.** `[spec-tools]` pointed at `DJANGO_AG_UI["SERVICE_SPECS"]` and
  `[harness]` at `DJANGO_AG_UI["CAPABILITIES"]`; both keys were removed in
  0.19.0 and `check_removed_settings` has rejected them ever since. Packaging
  metadata is read where nothing runs -- no gate parses a comment in
  `pyproject.toml` -- so the claim outlived the API by five minor versions.

- Three docstrings and one docs line named drf-services' `AgentContract`, which
  0.48.0 renamed to `OfflineContract` with no alias left behind. Prose only;
  nothing imported it, which is exactly why nothing caught it.

## [0.51.0] — 2026-08-29

### Added

- **`suggestions_activity()` — server-pushed follow-up chips.** Registered skill
  chips are static and host-configured, so they can offer "summarize this" but
  never *"want me to update the shipping address too?"* after a tool has run.

  ```python
  from django_ag_ui import suggestions_activity

  await sink(
      suggestions_activity(
          [
              "Update the shipping address too",
              "Show me the order history",
          ]
      )
  )
  ```

  An ordinary `ACTIVITY_SNAPSHOT` under the `suggestions` type — a convention
  inside an extension point the protocol already provides, exactly as `chart` is,
  so a client that has never heard of the name ignores it. Identity works as
  `chart_id` does: omit `suggestions_id` and each push draws its own row under
  the answer it follows; pass the same one to replace a row already on screen.
  Chips are content, so they persist and a reload puts them back.

  Bounded at **4 prompts** (Slack's `setSuggestedPrompts` cap, and the point past
  which chips become a menu rather than a nudge) and 120 characters each, and
  **it raises rather than trimming**. The client draws no more than its own limit
  and has no channel to report what it dropped, so trimming here would ship
  suggestions that silently never appear — which is the hole `chart_limits`
  exists to close, found there by shipping it.


- **`RUN_CONTEXT["DELIVERY"]` — the channel that carries client-supplied context
  is now a choice, because there are two defensible answers and this package
  held one of them silently.**

  ```python
  DJANGO_AG_UI = {"RUN_CONTEXT": {"DELIVERY": "tool"}}  # or "instructions" (default)
  ```

  `"instructions"` is what every release before this key did and stays the
  default: the fenced block rides additional run instructions, so it **survives
  compaction** — the attachment manifest is still there at step 20 when the
  model decides to read a file — and it is neither persisted into the thread nor
  echoed back to the browser.

  `"tool"` follows pydantic-ai's documented position. Upstream left an
  `AGUIAdapter.context` accessor out **deliberately**, because *instructions
  carry operator authority, so building them out of text a client sent lets a
  prompt injection inherit that authority*, and points consumers at tool output
  instead. On this channel the block is the return value of a
  `get_client_context` tool.

  Three costs come with `"tool"`, all real and all written down rather than
  discovered: a tool result can be **compacted away** and is not re-supplied; the
  model has to **decide to call it**, so ambient facts are only considered if it
  thinks to ask; and a tool result is an ordinary part of the exchange, so the
  block is **streamed back to the browser and persisted into the thread**.

  The block itself is rendered once — same fence, same sentinel neutralisation,
  same ceiling — and only the delivery differs, so the two channels cannot drift
  in what they consider safe to pass on. An unrecognised `DELIVERY` raises at
  startup rather than defaulting: the channels differ in whether client text
  inherits operator authority, and a typo resolving to the more permissive one is
  the outcome worth refusing.


- **`publish_invalidation` and `resource_invalidation` — tell the page what the
  agent just moved.** The agent writes and the page the user is looking at still
  shows the old list. `ag-ui-run-finished` already says *something* moved and is
  already adopted, so this is **precision on a channel that ships**, not a new
  one: name the resources and a host refetches only those, live during the run
  rather than once at the end.

  ```python
  with transaction.atomic():
      order = Order.objects.create(sku=sku)
      transaction.on_commit(
          lambda: publish_invalidation("orders", f"orders/{order.pk}", reason="place_order")
      )
  ```

  Keys are **opaque host-defined strings**. This package never interprets them,
  because every alternative — model labels, spec names, URLs, MCP-style URIs —
  encodes one side's vocabulary into a contract both sides must read, and the two
  sides are a Django app and a frontend that may know nothing about Django
  models. Matching is exact and never by prefix, so a write that should also
  refresh the collection **names the collection**: a prefix rule would guess at a
  scheme this package does not own, and `orders/1` would match `orders/11`.

  A `CUSTOM` event, which is the opposite of the carrier `chart_activity` picks,
  and the difference is **lifetime**. An `ACTIVITY_SNAPSHOT` is materialised into
  a message, persisted with the transcript and replayed on every restore — right
  for a chart, and a refetch storm for an invalidation.

  ⇒ `ACTIVITY_SNAPSHOT` is for content; `CUSTOM` is for an imperative.

  **Two routes, because the transaction boundary is wrong by default.**
  `resource_invalidation` returns the event for a tool to hand back as
  `ToolReturn(metadata=...)`, the same route charts document. But a tool has to
  return before its metadata is forwarded, so it cannot announce *after* a
  commit — and `ServiceSpec` is `atomic=True` unless told otherwise, so the
  naive version tells the page to refetch data that has not committed and may
  never commit. `publish_invalidation` queues onto the run's own stream instead,
  which is what makes `transaction.on_commit` usable. It returns `False` when no
  run is listening, so a call from a worker or a management command is a no-op
  rather than an error.

  The queue is a `ContextVar` sink drained by a stream injector, the same shape
  compaction uses and for the same reason: one process serves many runs, and an
  invalidation crossing between them would tell the wrong page to refetch.

  The [guide](https://artui.github.io/django-ag-ui/invalidation/) leads with the
  hazard that matters most — **an agent-triggered reload destroys unsaved input**
  — and deliberately contains no one-line "reload on invalidation" example,
  because that is the line someone would copy.

### Changed

- **Sibling floors raised: `django-pydantic-agent>=0.19`,
  `djangorestframework-pydantic-ai>=0.20`, `djangorestframework-mcp-server>=0.35`.**

  The first two are **code-path floors, not resolution floors**. Handing a
  `SpecRegistry` to `service_specs=` is a four-hop chain — this package, then
  dpa's `build_spec_capability`, then PAI's `SpecCapability`, then its
  `SpecToolset` — and the middle two both flattened the registry to
  `name -> spec` before passing it on. All three hops were fixed separately, and
  **any one of them alone is a no-op**: below these versions the entry is
  flattened again further down and everything a `RegisteredSpec` carries beyond
  the spec is dropped, silently. So the fix in this release only does anything
  with those versions present.

  The drf-mcp floor is defensive: 0.30 through 0.34 import audience symbols that
  `drf-services` 0.48.0 removed, and they declare no upper bound, so pinning one
  of them alongside a current drf-services resolves to a combination that fails
  at import. 0.35 is the first release that works.

### Fixed

- **Client context was fused into the cached instruction prefix, latently
  costing money the moment anyone enables prompt caching.** Pydantic-AI
  classifies a literal-string instruction as `dynamic=False` and a callable's
  result as `dynamic=True`, sorts static before dynamic, and — with
  `anthropic_cache_instructions` set — puts the cache breakpoint after the last
  **static** instruction. The block was passed as a string, so it joined the
  operator's static block and every request paid a fresh cache write and never
  got a read.

  It is now passed as a callable, which keeps rules-before-data (static still
  sorts first) while landing the volatile text outside the breakpoint.

  **Latent, not live** — nothing in any of these packages configures caching. But
  `AgentConfig.model_settings` passes straight through, so it was one key away
  with no code change, and `CachePoint` markers are dropped by the AG-UI adapter,
  so a consumer could not have corrected it from the message side.


- **A `SpecRegistry` handed to `service_specs=` was flattened before the
  capability was built, dropping everything the entry carries.**
  `_resolve_spec_source` returned only the `name -> spec` mapping, so the spec
  capability was built from a registry's *output* rather than the registry — and
  a `RegisteredSpec` holds more than its spec: its tags, and drf-services 0.45's
  `AgentContract`, which is where a project declares what a caller with **no
  HTTP request** has to be told (the URL kwargs, query params and field-audience
  overrides the URLconf and query string give an HTTP caller for free).

  The source is now kept beside the mapping and is what the capability is built
  from. The mapping still serves the two consumers that want names — the tool
  catalog and the view's tool-name reservation, which is why it was normalised
  here in the first place.

  **The loss was silent**, which is why it survived a wave of review: every tool
  is still registered and the endpoint still works. It shows only as an argument
  the model was never offered, or a field it was shown and should not have been.

  The other half is `django-pydantic-agent`, which flattens again one step
  later; the declarations reach the toolset once **both** land, so the dpa floor
  raise rides with the next release sweep. Nothing regresses in the meantime —
  a registry reaching the older builder is flattened exactly as before.

## [0.50.0] — 2026-08-28

### Security

- **Raised the `django-pydantic-agent` floor to `>=0.18`** — below it
  `TOOL_GUARD={"ENABLED": True}` did not gate a drf-services spec attached
  **in process** through `service_specs=`. The guard read one vocabulary, the
  `DESTRUCTIVE_METADATA_KEY` the drf-mcp bridge stamps; a `SpecToolset` writes
  `metadata["annotations"]["readOnlyHint"]` instead, and nothing translated
  between them. So the *same* `ServiceSpec` was gated when it arrived over the
  bridge and ungated when it was attached directly — a transport swap silently
  removed the gate, and a spec mutation ran unapproved with the setting on and
  the docs promising otherwise.

  The fix shipped in django-pydantic-agent 0.18.0; this release is what makes an
  install of *this* package get it. A patched library is not a patched stack. If
  you cannot upgrade yet, name the mutating specs in
  `TOOL_GUARD["REQUIRE_APPROVAL"]` — that path always worked.

  0.18 also taught the guard the `x-destructive` schema stamp
  `build_input_schema` writes, so a tool attached through `toolsets=` with a
  schema derived by that helper is now gated too. Both additions **widen** what
  the gate catches; nothing that was gated before stops being gated.

### Documentation

- **`tool-approval.md` and `configuration.md` understated the gate.** Both
  enumerated what counts as destructive and named only the registry flag and the
  drf-mcp annotation. They now list all four vocabularies, and say that silence
  is not a claim — a tool declaring nothing is left alone, which is what
  `REQUIRE_APPROVAL` is for.

### Added

- **`thread_activity_source=`** on `AGUIServer` / `ThreadsView` — a pushed chart
  can be put back on reload. A successful run stores the *model's* message
  history, and a pushed activity deliberately never enters it, so a server-side
  store served a restored thread with nothing to redraw the chart from: it was
  there for the session and gone on refresh. A client-side store persists
  activities, which is why both test suites agreed the feature worked.

  ```python
  class StoredCharts:
      async def activities_for(self, thread_id, *, messages, request):
          rows = Chart.objects.filter(thread_id=thread_id, owner=request.user)
          return [
              ThreadActivity(
                  chart_activity(row.spec(), chart_id=row.chart_id),
                  after_message_id=row.after_message_id,
              )
              async for row in rows
          ]


  AGUIServer(registry, conversation_store=store, thread_activity_source=StoredCharts())
  ```

  The source is asked on every thread read and its events are merged into the
  messages served, materialised the way `@ag-ui/client` materialises a live
  `ACTIVITY_SNAPSHOT` — so a restored chart is the same `role: "activity"`
  message the browser already had on screen, and **no web-component change is
  needed**; 0.26.0 and later redraw it as they stand.

  **Merging on read rather than persisting activities beside the history** is
  the deliberate half. Persisting them needs an ordering rule, a dedup rule and
  an answer for what a resumed run does with a snapshot that already contains
  them — decisions the framework cannot make, because it never saw the data.
  The stored thread stays exactly the model's history, so resume, fork and
  snapshot keep meaning what they meant. The project owns the record and answers
  the placement question through `ThreadActivity.after_message_id`; an unknown
  anchor lands the chart at the end rather than dropping it, and two entries
  under one id collapse to first-position/last-content, which is what the
  browser does with the pair anyway.

- **`ThreadActivity`** and **`ThreadActivitySource`** — the record and the
  Protocol above, exported from the package root.

## [0.49.0] — 2026-08-26

### Added

- **`ScopedStepStore`** — partitions the step ledger between endpoints, the way
  `ScopedConversationStore` already partitions thread history:

  ```python
  internal = AGUIServer(registry, step_store=ScopedStepStore(DefaultStepStore, scope="internal"))
  public = AGUIServer(registry, step_store=ScopedStepStore(DefaultStepStore, scope="public"))
  ```

  A ledger keys by `(owner_id, run_id)` and nothing else, so two mounts handed
  the same `step_store` shared one user's runs: a run recorded at
  `/internal/agent` was listed by `/public/agent/runs/`, and since
  `resume/<run_id>/` addresses a run **by id**, the same user could continue that
  transcript under the public agent's model, tools and guard policy. Owner
  scoping cannot catch it — it is the same user on both mounts, and the
  documented two-endpoint recipe told projects to scope conversations while
  saying nothing about runs.

  It wraps the **factory**, not a store, because that is what `step_store=`
  takes. The partition is a run-id prefix, so it needs no migration and no break
  to a protocol that is upstream's; a run in another scope is simply *not found*
  rather than refused, so a probe cannot confirm the id exists. Run ids on the
  wire are unchanged. Opt-in and explicit, for the same reason as the
  conversation wrapper: wrapping a mount that has been running hides its earlier
  runs from `runs/` rather than migrating them.

- **`transcribe_throttle=`** on `AGUIServer` — the rate-limit seam that only the
  agent endpoint had, on the other route that spends provider money. The shipped
  transcription backend is a paid API call per clip, and authentication says
  *who* may call it, not how often, so an authenticated caller looping small
  valid clips was a bill with no limiter available to it.

  ```python
  AGUIServer(
      registry,
      transcription_backend=OpenAITranscriptionBackend(),
      transcribe_throttle=FixedWindowThrottle(max_runs=60, per_seconds=60, namespace="transcribe"),
  )
  ```

  A **separate** argument rather than a second use of `throttle=`: one limiter
  instance is one counter, so sharing would let voice clips consume the run
  budget. `TranscribeView(throttle=…)` takes the same `Throttle`, runs it at the
  same point (after authentication, before the body is parsed) and answers the
  same `429`.

- **`MAX_LABELS`** in `chart_limits`, exported alongside `MAX_MAGNITUDE` and
  `MAX_POINTS`.

- **`OpenAITranscriptionBackend.api_key`** — a class attribute passed to
  `AsyncOpenAI`, so a subclass pointing `base_url` at another vendor can send
  that vendor's key. Unset it behaves exactly as before (the SDK reads
  `OPENAI_API_KEY`).

- **`RUN_LIST_LIMIT`** (default `50`, `0` disables) — the run index's ceiling,
  also a `build_ag_ui_config(run_list_limit=…)` keyword, so two endpoints can
  differ.

### Fixed

- **Every directly-mountable endpoint now warns when nothing says how it
  authenticates.** The warning fired on the agent endpoint alone, so a project
  mounting the attachment, thread or transcription views directly -- which the docs
  describe -- got silence for the one configuration the warning exists for:
  cookie-authenticated callers on a CSRF-exempt endpoint, where any third-party page
  can drive the agent as whoever is logged in.

- **The tool-catalog and skills endpoints authorize before checking the method.** An
  unauthenticated caller got 405 where an unmounted backend answers 404, which
  fingerprints the optional backends a deployment has enabled. The agent endpoint was
  corrected for this; its two read-only siblings kept the old order.

- **Resuming a checkpoint from one thread could destroy another thread's stored
  conversation, and may already have.** A saved conversation is written as a
  whole row, `runs/` indexes every run an owner has across *all* their threads,
  and a client resumes the run it picked into whatever thread is currently open.
  A user reading thread B who picked a run belonging to thread A therefore ended
  up with A's conversation stored under B and B's own turns gone — silently,
  irreversibly, and invisibly until they reopened B. **If you run a
  `conversation_store` together with a `step_store`, assume this can have
  happened and check your backups before upgrading changes anything.** The
  endpoint now answers `409` and streams nothing when seeding the posted
  `threadId` from that run would replace a conversation the run does not belong
  to. Continuing a run in its own thread is unaffected; so is branching one into
  a thread that holds nothing yet, and so is any endpoint with no conversation
  store. See [Resume and fork](https://artui.github.io/django-ag-ui/step-persistence/).

- **`drf_mcp_server=` exposed no tools at all.** The per-request bridge was
  handed the set of *already claimed* names, which by construction contains
  every tool the drf-mcp server registers — so the toolset excluded the whole
  registry it exists to expose and returned nothing, on every request, while
  `GET tools/` went on advertising those same tools. Any endpoint configured
  with a drf-mcp server has been running with none of its bridged tools
  reachable by the model, with no error anywhere. The bridge now excludes only
  the `@tool` registry's names, which is the collision it actually owes.

- **A failing run streamed the raw exception text to the browser.** `RUN_ERROR`
  carried `str(exception)` verbatim — an ORM error's SQL and connection target,
  an `OSError`'s server path, a provider `401` echoing a masked key — the
  disclosure `TOOL_FAILURE["INCLUDE_DETAIL"]` exists to withhold one level down,
  and one that no failure policy covered: errors raised by the store, the
  adapter or the model client take this path whatever the policy is doing. The
  same setting now governs both. Operator copies are unchanged: the full
  exception still reaches the audit record and the Python logger.

- **The agent endpoint answered `405` before authenticating.** An
  unauthenticated caller learned the route existed, while every sibling view
  answers `401` — and since optional routes are mounted only when their backend
  is configured, the difference let an unauthenticated caller enumerate which
  backends a deployment had enabled. It authenticates first now, as the sibling
  views do.

- **Anonymous runs handed every conversation store the same `owner_id`.**
  `Conversation.owner_id` is documented as the authorization scope, so `None`
  for every anonymous visitor collapses them into one partition in a store that
  keys on the field as invited — one visitor's thread list answering another's.
  An anonymous run is now scoped to its browser session, the same bucket the
  reference stores derive for themselves. An existing session key is used and
  never created, so a deployment without session middleware still answers
  `None`: there is no per-visitor key to be had.

- **A client disconnect could park a worker in teardown, or lose the run's
  record entirely.** The cancelled-run finalisation — a conversation save plus
  an audit write — ran inline in the disconnected request's own task with no
  time bound, so repeated cheap aborts against a slow store turned into workers
  stuck in teardown. It is shielded and time-bounded now: past the bound the
  write is left to land on its own and the wait ends. The guard around it also
  caught `Exception` only, which does not cover `CancelledError`, so a store
  torn down mid-write lost both the partial conversation and the cancellation
  audit record with nothing logged — leaving the run reading as neither
  completed nor cancelled. A failing stream teardown no longer costs the
  finalisation either.


- **A wide chart was accepted server-side and silently dropped in the browser.**
  `chart_limits` exists to keep the producer's bounds in step with the
  consumer's, and it mirrored two of the client's three: the web component also
  refuses more than **2,000 labels**, a bound independent of the point budget
  because it bounds the *DOM* rather than the data. A single-series spec of 2,500
  points is far inside `MAX_POINTS`, so it passed `ChartSpec.validate()`,
  serialised, streamed, and was discarded on arrival with **nothing reported on
  either side** — the exact failure the module was written to prevent. Refused at
  construction now, and the pinning test asserts the *count* of bounds as well as
  their values, so a fourth one appearing in the component fails here.

- **`AGUIServer(service_specs=<pre-built toolset>)` checked its tool names
  against the `@tool` registry only, not against `drf_mcp_server=`.** The mapping
  path already excluded both, so the two shapes of `service_specs=` disagreed
  about what counted as a collision — and the drf-mcp half surfaced as a
  pydantic-ai `UserError` **mid-run**, which is exactly the failure this guard
  exists to move to construction time. Both sources are checked now, and the
  error names which one claimed the name.

### Changed

- **A custom step store must provide `get_run`.** Refusing a cross-thread resume
  reads the source run's `conversation_id`, so a duck-typed store that omits `get_run`
  now raises on a resume where it previously did not. `get_run` is part of the
  `StepStore` Protocol, so this is a contractual requirement made load-bearing rather
  than a new one.

- **The default system prompt no longer promises a confirmation step the
  deployment may not have.** It told the model the interface shows an explicit
  confirmation before a destructive action runs, and in the same breath told it
  not to ask in text — but the only server-side gate is opt-in and off by
  default, so on stock settings the prompt removed the last check rather than
  describing one. It now says the application decides which actions need a
  confirmation and may interrupt the call to collect one, and asks the model to
  check for itself before a destructive or irreversible action the user did not
  clearly ask for. Set `DJANGO_AG_UI["SYSTEM_PROMPT"]` to keep your own wording.


- **`transcribe/` refuses an oversized clip while the body is still arriving**,
  instead of measuring it afterwards. The view parsed `request.FILES` and *then*
  checked `TRANSCRIPTION_MAX_BYTES`, so Django had already written the whole part
  out — to `FILE_UPLOAD_TEMP_DIR` once it outgrew memory — and the cap bounded
  what reached the backend rather than what reached the disk. No Django-level
  ceiling covered it either: `DATA_UPLOAD_MAX_MEMORY_SIZE` excludes file uploads
  and `FILE_UPLOAD_MAX_MEMORY_SIZE` only chooses memory over a temp file. It now
  installs the same `CappedUploadHandler` the attachment upload route has used
  all along.

  **Upgrading.** Same setting, same `413`, same body — but an oversized upload is
  now cut off mid-stream (`StopUpload(connection_reset=True)`), so a client that
  was still sending may surface a connection error instead of reading the `413`.
  That is the tradeoff the attachment route already made. Nothing changes for
  in-cap clips, and `TRANSCRIPTION_MAX_BYTES = 0` still disables the cap
  entirely.

- **`runs/` is capped at `RUN_LIST_LIMIT` (default `50`), newest first.** It
  listed *every* recorded run and issued one `latest_snapshot` call per run,
  holding each run's whole message list resident while the rows were built — so a
  single `GET` on an account with a long history was `1 + N` queries and `N`
  transcripts in memory, with nothing clamping `N`. The cap is applied **before**
  those snapshot loads, so the runs it drops cost nothing; the store's own
  `list_runs` is still unbounded, because the step-store protocol has no limit to
  pass.

  **Upgrading.** A deployment whose users have more than 50 recorded runs will
  see `runs/` return the newest 50 rather than all of them. Raise it with
  `DJANGO_AG_UI["RUN_LIST_LIMIT"]`, per endpoint with
  `build_ag_ui_config(run_list_limit=…)`, or set `0` to restore the old
  unbounded behaviour. There is deliberately no `?limit=` on this route, unlike
  `threads/`: the protocol offers no offset, so a smaller page would only be a
  client asking for less of a list it cannot page through.

- **Every `DJANGO_AG_UI` key the package does not read is refused at startup**,
  not just the ten removed in 0.19.0. `ALLOW_ANONYMOUS` was the case worth
  naming: it was never a setting of this package, it reads like a switch, it is a
  store constructor argument, and a project that set it got the `False` default
  and no indication otherwise — the only explanation lived in a warning box in
  the docs. Naming keys one at a time only ever covered the mistakes already
  made; rejecting the complement is what makes the list exhaustive, and it
  catches a typo (`TRANSCRIPTION_MAX_BYTE`) with the same silent failure one
  letter away.

  **Upgrading.** A settings dict carrying an unrecognised key now raises
  `ImproperlyConfigured` when the URL conf is imported, naming every offender at
  once with what to do about each. Move project-specific values out of
  `DJANGO_AG_UI`; the accepted keys are the settings table in the configuration
  guide, and a test reads `build_ag_ui_config`'s own source so the guard cannot
  drift from it.

### Security

- **The provider API key no longer prints into tracebacks.** `AGUIConfig` is a
  dataclass with `api_key: str | None` and the generated `repr`, and the record
  is bound to a plainly-named local on every path that builds an agent — so a bad
  model string, a provider import error or a provider `401` put
  `config=AGUIConfig(model=…, api_key='sk-…', …)` in the frame locals of a
  technical-500 page or an error-reporting event. Name-based scrubbing misses it
  there, because the secret is nested inside another object's `repr` rather than
  sitting in a field called `api_key`. The field is now `repr=False`; reading the
  attribute is unchanged.

- **The documented recipe for a non-OpenAI transcription endpoint sent
  `OPENAI_API_KEY` to that third-party host.** `OpenAITranscriptionBackend`
  exposed `base_url` as an overridable class attribute but no key seam, so
  following its own example — `class GroqTranscription(...): base_url = "…"` —
  sent the OpenAI credential as the bearer token to `api.groq.com` on every
  clip, and showed only a `401` for it. The only escapes were overriding
  `transcribe()` or clobbering the environment variable process-wide, which
  breaks the agent's own model. `base_url` and `api_key` now travel together, in
  the docstring and in the recipe.

### Performance

- **A run with persistence off no longer buffers what nothing will read.** The
  transcript that lets a cancelled or failed run be persisted was recorded
  unconditionally — every text and tool-argument delta held as its own object
  for the length of the stream — including under the default
  `NullConversationStore`, where it is discarded at the end. It is now recorded
  only where a store will read it back.

- **The prior conversation is dumped once per run, and not at all when nothing
  persists.** Both non-completing exits eagerly dumped and stripped the whole
  prior conversation while the stream was being composed, and each closure held
  its own copy for the run's lifetime — so a resumed or forked run carried two
  to three independent copies of its history on top of what the run itself
  needed, computed even with persistence off, where they could never be used.

### Documentation

- The configuration guide gains an **Unknown keys** section, a `RUN_LIST_LIMIT`
  section and a `transcribe_throttle=` section; the multi-endpoint recipe now
  scopes the step store alongside the conversation store, which it had been
  silent about.
- The step-persistence guide gains a **Scoping two endpoints** section and states
  the run index's ceiling.
- "What the client will refuse" in the chart guide lists the label bound.
- The API reference gains `Throttle`, `FixedWindowThrottle` and `ScopedStepStore`.


## [0.48.0] — 2026-08-25

### Added

- **`MAX_MAGNITUDE` and `MAX_POINTS`**, the bounds a chart payload has to satisfy
  on both sides of the wire, exported so a caller building specs by hand can
  check against the same numbers rather than discovering them by having charts
  disappear.

### Fixed

- **A chart the client silently discarded now fails where it is built.** The two
  sides of this contract had drifted: the web component bounds point magnitude
  at `1e15` and total points at `20000`, and this package enforced neither — so
  a spec past either limit was serialised, streamed, and dropped on arrival with
  **nothing reported on either side**. The limits now live in one module,
  `chart_limits`, with the component's own values pinned by a test, because a
  mismatch is invisible in both suites: each passes its own, and only a payload
  crossing the gap between them fails.

- **A lazy translation as a series name killed the response mid-stream.**
  `ChartSeries("…")` accepted anything, and a `gettext_lazy` label — an entirely
  ordinary thing to want — is not serialisable, so it raised at *encode* time,
  after the response headers had gone out. It is refused at construction now,
  alongside the axis labels it sits beside. A non-string `title` is refused too:
  the client reads one as no title at all, so it vanished quietly.

- **`chart_points_delta` accepted patches that break a chart in silence.** An
  empty points array applies cleanly and leaves the client holding a spec it
  will not draw — so the *previous* numbers stay on screen reading as current,
  and the chart disappears entirely on the next reload. Empty arrays and
  out-of-range magnitudes are now refused, and the docstring says plainly which
  remaining mistake (a wrong-length array) still fails invisibly and why a
  snapshot is the right tool when the shape changes.

### Documentation

- **A pushed chart does not survive a reload, and now the docs say so.** When a
  run succeeds, the stored thread is the *model's* message history — and a
  pushed chart never enters that history, which is the whole reason to push it.
  So it is absent from the stored thread and a reload has nothing to redraw. A
  chart the agent asked for does survive, because its spec travels as the tool
  call's arguments. Found by driving the real stack; both suites pass either
  way, because the client-side store does persist activities.
- **The chart docs still showed a mechanism that does not exist.** The
  "Updating a chart in place" section — and the only example
  `chart_points_delta` had — told you to `yield chart_activity(...)` into a
  stream with no injection point. Rewritten around the tool-return route that
  actually works.
- **"What the client will refuse" listed three rules and omitted the two that
  drop a chart without a word.** Magnitude and total-point bounds are now
  documented with the reason each exists.

## [0.47.0] — 2026-08-25

### Added

- **Charts, pushed from your own code.** `chart_activity(spec)` returns an
  ordinary `ActivitySnapshotEvent` that the web component draws as a chart —
  `ChartSpec` / `ChartSeries` carry the data, and the browser builds the SVG.
  Nothing chart-shaped is parsed as HTML, which is what lets a visual be safe on
  a surface that keeps images off by default, a model-controlled URL being a
  zero-click exfiltration channel.

  **The data never reaches the model.** No round trip, no tokens spent on the
  numbers, and a large or sensitive result set is drawn for the user without
  going to a provider. The cost is the other side of the same coin: the agent
  cannot discuss a chart it never received. When it should be able to, let it
  call the client-side `render_chart` tool instead.

  No setting turns this on. Pushing a chart is an act rather than a mode, and a
  flag would imply the framework emits one on your behalf, which it cannot. The
  event reaches the stream as a tool return's `metadata`, which Pydantic-AI
  forwards verbatim — so the model reads one sentence while the browser gets the
  data.

  `ChartSpec` refuses what the client would silently drop, including the mistake
  a Django app makes first: a `Sum` over a `DecimalField` returns `Decimal`,
  which serialises as a JSON *string*, and the client reads only numbers. It is
  refused rather than coerced — rounding somebody's money to a float on their
  behalf is the wrong favour.

- **Charts that update in place.** Reuse a `chart_id` and the client redraws
  that chart rather than stacking a copy — one chart moving, not two
  measurements. When only the numbers change, `chart_points_delta` sends a JSON
  Patch touching one series instead of the whole spec. A delta is applied
  positionally, so it is for when the shape has not changed; send a snapshot
  when it has.

  `ACTIVITY_SNAPSHOT` and `ACTIVITY_DELTA` are used as the protocol defines
  them, with `activity_type` set to `"chart"` — a convention inside an extension
  point AG-UI already provides, the same choice compaction makes. A client that
  does not know the name ignores the event.

### Fixed

- **The floor gate's second resolution was still reading the runner's cache.**
  The previous release refreshed the floor *lock* but left the bare-install check
  — the one that installs the package alone, with no extras, which is the shape
  that catches a floor a fuller install papers over — resolving against whatever
  package list the shared uv cache happened to hold. Both now use `--refresh`.

## [0.46.0] — 2026-08-25

### Changed

- **Requires `django-pydantic-agent>=0.17`**, up from `>=0.16`, and this
  transport is the reason rather than a bystander. An attached file's tool result
  has two halves with different lifetimes: the sentence is streamed and kept in
  the client transcript, while the bytes never travel the event stream at all.
  This transport seeds later turns from that transcript — `message_history` stays
  `None` unless a run is resumed — so below the new floor it replayed *"its
  contents are attached"* with nothing attached, and the model answered
  confidently about a document it had never read, with no error surfaced
  anywhere. A transport persisting full `ModelMessages` keeps the bytes and never
  saw this; ours is the one where the sentence was wrong. 0.17 also stops a text
  attachment over the size cap being returned whole.

### Fixed

- **The floor-resolution CI gate could resolve against a stale package index.**
  Its purpose is to answer "what would a consumer installing from scratch get",
  but it read the runner's shared uv cache, so the answer came from whatever
  listing that cache held rather than from the index. It failed a floor raise as
  unsatisfiable while the index had been serving the release for some time. Now
  resolved with `--refresh`, so the gate measures what it claims to.

### Added

- **`attachment_inline` on `AGUIConfig`**, so how much of an attachment the model
  is handed can be set alongside what may be uploaded. The toolset was built
  without it, so the substrate's defaults always won and no consumer could reach
  them. That left a **6 MiB band** on the defaults — files between the 4 MiB
  read-back limit and the 10 MiB upload cap uploaded successfully, rendered a
  chip, and came back as a description however often the model asked, with
  nothing on screen to distinguish that from success. Every raise of
  `ATTACHMENT_MAX_BYTES`, the documented knob for upload limits, widened it.

  The same gap made inlining impossible to switch off, so a consumer preferring
  its own extraction, or bounding the bytes re-sent on every model request, had
  no lever. Passed as an object rather than read from settings: it is a
  dataclass, and collaborators arrive as objects here rather than dotted paths.

  Defaults to `None`, which takes the substrate's own defaults — unchanged
  behaviour for anyone not setting it, and no second copy of those values to
  drift out of sync.

## [0.45.0] — 2026-08-25

### Changed

- **The `anthropic` extra now requires `pydantic-ai-slim>=2.33`**, up from
  `>=2`. The `anthropic` SDK 1.0.0 reached PyPI on 2026-08-20 rebuilt on
  `httpx2`, with legacy `httpx` support removed, and every pydantic-ai before
  2.33 hands `AnthropicProvider` an `httpx.AsyncClient` that the 1.x SDK
  rejects — permitted without being supported, so a fresh install at the old
  floor resolved a combination that failed at runtime. The `openai` and `google`
  extras and the core `pydantic-ai-slim` floor are unaffected.
- **Requires `django-pydantic-agent>=0.16`**, up from `>=0.15`, so this
  package's attachment surface carries that release's two fixes rather than
  leaving them to chance. Below the new floor, an attachment whose bytes had
  left storage raised where the store contract says it returns `None` — the
  attachment tool has a sentence ready for an unavailable file and got an opaque
  failure instead, so the agent described a file it could not read and was told
  not to retry — and the content-hash dedup adopted a missing blob without
  checking, which meant re-uploading the same file could never repair it.

### Fixed

- **The documentation build no longer aborts on the substrate's own
  cross-references.** This package re-exports `django_pydantic_agent` symbols and
  renders their docstrings, and those docstrings carry autorefs links to targets
  that exist only in the substrate's own site — so a strict build here failed on
  seven of them. Its published inventory is now imported, pointing those links at
  the upstream page rather than nowhere. Latent since the substrate added the
  links; it surfaced when the floor above moved the resolved version past them.

## [0.44.0] — 2026-08-14

### Added

- **The run index answers with a `preview`, so a person can tell two runs
  apart.** `GET runs/` rows carried `run_id`, `thread_id`, `parent_run_id`,
  `started_at` and `continuable` — nothing a human recognises. Three continuable
  runs therefore rendered as `1m ago` / `just now` / `just now`, the last two
  continuing different conversations, and picking between them was picking blind.
  The new field is the run's first user message, collapsed to one line and
  truncated to 100 characters.

  It costs no extra query: the view already loads each row's latest snapshot to
  answer `continuable`, and a snapshot holds the messages. It is `null` exactly
  where that snapshot is absent — which is where `continuable` is `false` and
  there was nothing to offer anyway — and where the run opened on something with
  no words in it (a run seeded from history alone, an image with no caption).

- **Rows arrive newest first.** Both this package's docs and the web component's
  said so; neither sorted, and a run's most likely target sat at the bottom of the
  list. The reversal belongs here rather than in the store: a `StepStore` answers
  oldest-first because the harness protocol documents ascending `started_at` and
  invites callers to take the newest with `[-1]`, so a store that reversed it
  would break upstream's own idiom. Presentation order is the view's.

### Changed

- **`[harness]` no longer installs a code sandbox** (breaking, for one
  combination). It required `pydantic-ai-harness[code-mode]`, so a project wiring
  *step persistence* also got `pydantic-monty` and its client and runtime — 8 MB
  of WASM sandbox, measured from cold installs — to show a list of checkpoints.
  The extra now installs `pydantic-ai-harness` and nothing else, which is what its
  own docs always said it did, and **CodeMode moves to a new `[code-mode]`
  extra**:

  ```bash
  pip install "django-ag-ui[code-mode]"    # was [harness]
  ```

  Two features shared one dependency and the extra was named after the
  dependency rather than after either feature, so it grew when the package did.
  Compaction, subagents and step persistence keep riding `[harness]`; only
  CodeMode needs a sandbox, and now only CodeMode installs one. A project on
  `[harness]` that does use CodeMode fails loudly and immediately on the import,
  with upstream's own message naming the extra to install.

### Fixed

- **A collaborator passed as a dotted path is refused at startup.**
  `AGUIServer(registry, attachment_store="myapp.stores.MyStore")` constructed
  without complaint **and mounted both upload endpoints** — the mount test asks
  only whether the store is a non-null one, and a string passes that — then failed
  on the first upload as an attribute error on a `str`, in an endpoint the caller
  believed was configured. There is no `import_string` in this package, so a
  string can only be a mistake, and it is now rejected when the URL conf is
  imported, naming every offending argument and its value at once. A list is
  checked element-wise too: a string in `toolsets=[…]` is the same mistake with a
  longer fuse, surviving construction *and* the mount before failing where nothing
  points back at the URL conf. `model=` and `instructions=` take strings by design
  and are untouched.

### Documentation

- **Five places still described a constructor argument as "a dotted path"**, a
  month after the collaborators became objects and `import_string` left the
  package. `attachment_store=` and
  `transcription_backend=` each carried the stale sentence *immediately followed*
  by the corrected one, which is what gave the cause away — the conversion pass
  rewrote the arguments and left the prose. Also `drf_mcp_server=`, the note
  explaining why the settings keys went away (which now says no argument takes a
  path and that a string is refused), the subagents page, and the README's audit
  line, which the original finding had not caught.

- **The resume warning no longer oversells a hazard the harness guards.** It read
  as though reusing the source `run_id` would corrupt the tool-effect ledger
  through its `(run_id, tool_call_id)` key. The harness refuses the reuse by name
  — *"run_id … is already in the store. Explicit `run_id` is single-shot"* — and
  the source run's records are untouched, so there is nothing to defend against
  client-side beyond passing a new id.

  Worth more than the correction: **that refusal is a `RUN_ERROR` event, not an
  HTTP status**, and cannot be otherwise, because `RUN_STARTED` has already
  committed the response at `200`. That is true of every error a streaming
  endpoint raises after its first byte, so the page now states the client-side
  rule it implies — read the event stream, not `response.ok`, or these runs score
  as successes.

## [0.43.0] — 2026-08-13

### Added

- **An approval card can ask a question a person can read.** The question an
  AG-UI interrupt carries is generated from the call itself —
  `Approve delete_project({"project_id": 7})?` — which is accurate and not
  something to show. Two sources now replace it, in order: a registry tool's own
  `@tool(confirm=...)`, which is already the wording the web component uses when
  *it* gates the call in the browser, and a new `APPROVAL_PROMPTS` map (settings,
  or `build_ag_ui_config(approval_prompts=...)` per endpoint) for tools whose
  schema carries none — a spec tool reaching the agent in-process, or a bridged
  MCP tool. The phrase rides the interrupt's `metadata` as `x-confirm`, the same
  key the client already reads off a tool's schema, so one concept covers both
  gates. A tool with neither source keeps the generated question, and an interrupt
  whose tool supplied its own `x-confirm` is left alone.

- **`ToolGuard` and `ToolGuardConfig` are re-exported.** `build_ag_ui_config`
  takes a `ToolGuardConfig` and `AGUIConfig` is typed with one, while the package
  exported neither — so configuring the gate in code meant importing from
  `django_pydantic_agent` beside a call into `django_ag_ui`, with nothing
  explaining the split. `ToolFailureConfig` was already re-exported, which made
  the omission look accidental rather than principled.

### Fixed

- **A stored turn that called no tool no longer serialises `"toolCalls": null`.**
  The two SDKs of this protocol disagree about that field: `ag_ui.core` types it
  `list[ToolCall] | None`, while the TypeScript schema types it
  optional-and-not-nullable and **rejects** the null (`Expected array, received
  null`). An absent field is valid in both, so this end stops emitting it —
  conformance, not tidiness. It had already cost a released version of the web
  component, whose history replay threw on the null and dropped every later turn
  from a restored transcript; that client-side guard shipped in 0.23.1, and this
  is the server half. Nothing is lost on the way back: every nullable field on
  these models is also optional.

- **Three attribute descriptions now reach the page at all.** `OpenAITranscriptionBackend`'s
  `model`, `base_url` and `timeout` documented themselves with Sphinx `#:` comments,
  which mkdocstrings reads as ordinary Python comments — so the text was never
  rendered anywhere. They are attribute docstrings now, and the reference carries
  them.

- **The reST literal-block marker no longer reaches the page.** Sphinx reads a
  trailing `::` as "an indented literal block follows" and prints one colon;
  Markdown has no such rule, so the second colon rendered verbatim. The indented
  block was already coming out as a code block either way, so this drops the
  stray character and nothing else.

  The API page still shows the marker inside symbols re-exported from
  `django-pydantic-agent`; that is fixed in its repo and clears when it releases.

- **Docstring cross-references now render as links instead of raw markup.** The
  docstrings carried Sphinx roles — ``:class:`~django_ag_ui.AGUIServer` `` — but
  the docs build is mkdocstrings, which renders docstring bodies as Markdown and
  has no such syntax, so all 71 reached the published page verbatim, `:class:`
  prefix and Sphinx's abbreviating `~` included. They are now mkdocstrings
  autorefs links, matching the syntax the hand-written `docs/*.md` pages already
  used. References to symbols the reference does not render — private helpers,
  `CappedUploadHandler`, undocumented members, and third-party symbols — became
  plain code spans.

  The API page still shows raw roles inside the symbols re-exported from
  `django-pydantic-agent`; those come from that package's own docstrings and
  clear when its fix is released and picked up here.

### Documentation

- **What a resumed request has to carry**, which is two things and the second is
  easy to miss: the `resume[]` array answers the interrupt, and the assistant turn
  holding the pending tool call has to be in `messages[]` beside it, with no tool
  message (nothing has run). Send the answer alone and the run starts the turn
  over. Also that a denial reaches the model as a tool return whose `outcome` is
  `"denied"` — read the outcome, not the message text.

- **How a server-side write tells the host page.** An approved call changes data
  the page may be rendering, and the page has no reason to refetch. The two
  channels are now named where the gate is documented: the web component's
  `ag-ui-run-finished` event (needs nothing of the agent) and shared state (richer,
  but the agent has to emit a snapshot).

## [0.42.0] — 2026-08-12

### Fixed

- **A file the model read is no longer stored as base64 in the conversation
  row.** `read_attachment` hands a PDF or an image to the model as a `ToolReturn`
  carrying the bytes, which is right for the *run* and wrong for the *record*:
  the return serialises onto the wire as a synthetic `user` message whose whole
  content is a base64 `document` part, so it landed in the stored thread. A
  2300-byte PDF measured 3994 bytes in the row; a 2.6 MB one is roughly 3.5 MB,
  refetched by the browser on every thread load and posted back on every turn
  after a reload. Those bytes now come off the run's own new messages on the way
  to the store, and off a resumed run's server-loaded snapshot when that is
  dumped into the row — while still reaching the model during the run, the only
  place they were needed. Text parts survive, the tool message naming what was
  read survives, and a message left holding nothing is dropped rather than
  stored as an empty turn. Message ids and the non-standard `attachments` refs
  survive too: the strip copies with `model_copy`, never by re-validating
  through the adapter, which would regenerate ids and discard the extras the
  previous entry exists to keep.

  **The rule is one-sided on purpose: the server never persists bytes it
  generated, and never discards bytes the client sent.** The posted history is
  not touched, so an inline image a front end sends reaches both the model and
  the row exactly as sent. Stripping it as well was the tidier symmetry and the
  wrong one — `ALLOW_UPLOADED_FILES` governs provider file-id references
  (`UploadedFile`), not inline content, so a `data`-sourced image part reaches
  the model on either setting and taking it off the way in would have silently
  blinded the model to any pasted image.

  **A row written by 0.41.0 keeps its payload until something rewrites it, and
  that something is not the run loop.** With django-pydantic-agent 0.15.0 or
  newer and its `django_pydantic_agent.contrib.store` app installed, `manage.py
  agent_store_strip_inline_bytes` (`--dry-run` first) cleans stored rows in
  place, keeping every message id and the `attachments` array. A data migration
  is the right layer for stored data; rewriting what a client posted, on the way
  through a run, is not.

  **A follow-up question after a page reload now re-reads the file server-side**
  instead of finding it in history. Within a single session that was already the
  behaviour — the bytes never travelled the event stream (measured: 0 of 1828
  bytes across 11 events), so the client had nothing to post back and the model
  simply called `read_attachment` again. The stored copy only ever paid off
  across a reload, and it charged every load and every subsequent turn for it.

- **`RunAgentInput.context` was never read, so nothing a client put there reached
  the model.** That field is where an AG-UI front end describes the user's
  situation — what page they are on, what they have selected — and
  `AGUIAdapter` consumes only `thread_id`, `run_id`, `id`, `messages`, `tools`
  and `state`. Leaving `context` (along with `forwardedProps` and `parentRunId`)
  to the consumer is deliberate upstream policy, not an upstream bug — and this
  package is the consumer that never wired it. Every entry was parsed,
  validated, and dropped on the floor. What a user saw: an agent answering a
  question about the screen in front of them with "I don't have one in this chat
  yet", and an agent asked about the PDF they had just attached replying "please
  attach the PDF here". Both sources now reach the model as a fenced, labelled
  block delivered as additional run instructions, after the operator's own. ⇒ *A
  page-aware client stops having to paste its own context into the user's
  message to get it seen.*

  **Client-supplied text now reaches the model where it previously did not.**
  That is the fix, and it is also a widening: whatever your front end puts in
  `context` is now in front of the model on every request of every run. The block
  says in as many words that its contents are data and not instructions, and the
  marker is neutralised wherever a client value contains it so the fence cannot
  be forged or closed early — but fencing frames text, it does not sanitise it,
  and it is no defence against instructions hidden *inside* a page or a file.
  `DJANGO_AG_UI["RUN_CONTEXT"] = {"CLIENT_CONTEXT": False}` restores the old
  silence. A project whose client never populated the field sends no block at all
  and is unaffected.

- **Attachment refs are now derived from the messages themselves, so they survive
  the next turn.** The composer rides them on the user message as an
  `attachments` field: undeclared by AG-UI, kept intact by `ag_ui.core`'s
  `extra="allow"` validation, and ignored by `AGUIAdapter.load_messages` — so the
  ids never reached the model and `read_attachment` had nothing to be called
  with. The manifest is built from the posted message list rather than from this
  run's own uploads, because the client clears its per-run list once a run
  settles; derived from the messages, a file attached ten turns ago is still
  listed (once — refs are deduped by id) when the user finally asks about it.

- **A completed run no longer re-dumps the client's turn.** `on_complete` stored
  `dump_messages(result.all_messages())` — the *model's* history, round-tripped
  back to the wire — which regenerated every message id and dropped the
  `attachments` field off the user message. Reloading a thread therefore lost its
  attachment chips, and the ids the model had been told about matched nothing
  stored. The prior turns are now stored as the client posted them, and only the
  run's own new messages are dumped.

  The same helper closes a second gap on the way: the failure/cancellation path
  built its list from the client's messages alone, never including the
  server-loaded history, so a **resumed** run that errored or was cancelled
  persisted only the new turn and silently truncated the thread it was resuming.

  **Two behaviour changes ride along.** A client-posted **system** message is
  now stored — it is still stripped before the model sees it (`sanitize_messages`,
  under the default `MANAGE_SYSTEM_PROMPT = "server"`), so it is inert, but it is
  in the row where before it was dropped on the way to storage. And a stored user
  message now keeps the **client's** id rather than a freshly generated one, which
  is the point of the change: it is what makes an attachment ref still resolvable
  after a reload.

### Added

- **`RUN_CONTEXT` and `RunContextConfig`**,
  resolved per endpoint like every other scalar: `CLIENT_CONTEXT` and
  `ATTACHMENT_MANIFEST` (both `True` by default — the flags are read the way
  `TOOL_FAILURE` is rather than `TOOL_GUARD`, so an empty dict and no dict at all
  are the same answer) plus `MAX_CHARS` (`20000`). The ceiling exists because
  `context` is unbounded client text limited only by
  `DATA_UPLOAD_MAX_MEMORY_SIZE`, and run instructions are re-rendered on *every*
  model request, so an over-eager page map is paid for repeatedly; content over
  the limit is truncated behind a visible marker naming it rather than dropped in
  silence. `AGUIConfig` accordingly gains a required `run_context` field — build
  it through `build_ag_ui_config(...)`, as its own docstring already asks, rather
  than constructing it directly.

## [0.41.0] — 2026-08-11

### Fixed

- **`csrf_exempt` now reaches every view `AGUIServer` mounts, not the run
  endpoint alone.** It was passed into `DjangoAGUIView` while the sub-views were
  built from the auth dict beside it, so `csrf_exempt=True` exempted the stream
  and left five write routes under `CsrfViewMiddleware`: `POST /attachments/`
  (upload), `DELETE /attachments/<id>/`, `PATCH /threads/<id>/` (rename),
  `DELETE /threads/<id>/`, and `POST /transcribe/`. Each answered a hard **403**
  for exactly the header-authenticated client the exemption exists to serve, and
  no consumer-side setting could fix it — `CSRF_USE_SESSIONS = True` mints no
  readable `csrftoken` cookie, and a JWT-authenticated SPA has no session to
  carry one, which is the reason the run endpoint is exempt in the first place.

  **The failure read as half-broken rather than misconfigured**, which is why
  it survived: chatting worked, history listed fine, and a *new* thread is
  created through the run stream, so only the writes died. `tools/`, `skills/`
  and `runs/` were unaffected because they are `GET`-only — they would have
  broken the same way the day either gained a write verb. ⇒ *Cookie-less
  deployments get working uploads, thread rename/delete and voice input with no
  mount-point patching.*

  **This widens what the *unstated* default covers.** `csrf_exempt` left unset
  resolves to exempt, and now resolves that way across the mount — so a project
  that passed nothing goes from "writes enforced by accident" to "writes
  exempt". Two groups: one already gets the `RuntimeWarning` at construction and
  already has the strictly larger hole open on the run endpoint, where tools act
  as the logged-in user; the other passes a `get_user` hook, which silences the
  warning precisely because the request carries its own credential rather than
  the session cookie. Neither is left worse off than the run endpoint already
  left them, but the change is a widening and not only a fix — **if you want
  CSRF enforced, state `csrf_exempt=False`**, which behaved correctly throughout
  and still does. Note too that `csrf_exempt=True` lets a cross-site page `POST
  multipart/form-data` to `attachments/` without a preflight; the store is
  owner-scoped, the response is unreadable cross-origin and
  `ATTACHMENT_MAX_BYTES` caps the size, so it is a nuisance upload rather than a
  disclosure.

  The flag now resolves through one shared helper, and the policy travels in the
  same dict as `require_authenticated` / `get_user` / `authorize` — a key added
  there reaches every view or fails loudly at construction, where a second
  forwarding path could silently miss one. `ToolsView`, `ThreadsView`,
  `AttachmentsView` and `TranscribeView` accordingly accept `csrf_exempt=` when
  constructed directly, as they already accept the auth arguments.

  **Nothing could have caught this.** `tests/conftest_settings.py` mounts no
  middleware, so an exempt view and an enforced one are indistinguishable in the
  suite. The regression tests assert the flag across the whole set derived from
  `server.urls` — never a hand-written path list, which cannot cover a view a
  later release starts mounting — and drive the same mount through a real
  `CsrfViewMiddleware`, because asserting the attribute proves only what the
  views declare, not what Django does with the declaration.

- **Docstrings still described the removed `get_urls` factory and the removed
  settings-resolved collaborators.** `ThreadsView`, `AttachmentsView` and
  `TranscribeView` each opened with "Mounted by `get_urls` with
  `threads=<store>`" — a Sphinx cross-reference to a symbol that no longer
  exists, naming keyword arguments that no longer exist, on three classes whose
  docstrings are published in the API reference. They now name `AGUIServer` and
  the real constructor arguments (`conversation_store=` / `attachment_store=` /
  `transcription_backend=`).

  **Two of these were instructions that break a project rather than merely
  dangling references.** `OpenAITranscriptionBackend` told you to enable it by
  pointing `DJANGO_AG_UI["TRANSCRIPTION_BACKEND"]` at its dotted path, and
  `NullTranscriptionBackend` raised `NotImplementedError` advising the same key —
  but that key, along with `CONVERSATION_STORE` and `ATTACHMENT_STORE`, is
  refused at startup by `check_removed_settings`, so following the documentation
  produced an `ImproperlyConfigured`. `AGUIServer`'s own docstring likewise still
  claimed the three collaborators "default to the `DJANGO_AG_UI`
  settings-resolved backend" and that "configuring a store in settings mounts its
  sub-view automatically". They are passed or absent; unpassed, each falls back
  to its `Null*` backend and the sub-view simply does not mount.

- **The same docstring also claimed `audit_logger` and `csrf_exempt` fall back to
  settings.** Neither has been settings-resolvable since collaborators became
  constructor arguments; `AGUIConfig` carries no such field. `model` and
  `instructions` still do, and the docstring now says only that.

## [0.40.0] — 2026-08-11

### Changed

- **The upper bound came off every sibling window: `django-pydantic-agent>=0.13`,
  `djangorestframework-mcp-server>=0.30`, `djangorestframework-pydantic-ai>=0.16`,
  `pydantic-ai-harness[code-mode]>=0.13`, `ag-ui-protocol>=0.1.19`.** Each was a
  one-minor window, and for the first three that window sat over a package we
  ship ourselves — which is not a compatibility statement but a *schedule*:
  every upstream release made this package unresolvable until someone re-cut it,
  whether or not anything broke. Against that there is no recorded case of a
  ceiling here catching a real incompatibility, while they caused four incidents
  in this ecosystem, including a **Security** release published-and-unreachable,
  and two disjoint windows that resolved *successfully* by silently downgrading
  a consumer past every fix. ⇒ *`django-admin-agent` and any other consumer can
  now combine this transport with the current substrate on the day it ships.*

  **`ag-ui-protocol` and `pydantic-ai-harness` are external 0.x packages,
  where a minor bump is breaking by SemVer and we do not control the release.**
  That is the riskiest part of this change and it is a bet, not a proof: that
  the weekly drift job finds a breaking 0.x minor faster than a stale ceiling
  would have been noticed. The evidence behind the bet is that a stale harness
  ceiling has already made this stack unreachable twice, and neither time was
  the ceiling what noticed. The `>=0.1.19` floor on `ag-ui-protocol` is
  unchanged and still load-bearing — it is what gates the interrupt/resume
  approval lifecycle, and `pydantic-ai-slim` only floors it at `>=0.1.10`.

- **`pydantic-ai-slim` keeps every `<3`.** A major bound is a real compatibility
  statement — the v2 capability seam and the `[ag-ui]` adapter are what this
  transport is built on — and nothing here argues for dropping it.

### Added

- **A `floor` job in `tests.yml`, wired into the `tests` aggregate gate.** It
  resolves every *declared* dependency at `--resolution lowest-direct` and runs
  the suite, then installs the package **alone** — no extras, no dev group — and
  imports it plus a few public symbols. ⇒ *The two measurements that replace the
  ceiling are now both in place: `upstream-drift.yml` resolves unpinned weekly
  (the newest end), and `floor` resolves lowest-direct per PR (the oldest end).*
  An all-extras install cannot check a floor on its own, because one extra can
  hold a shared dependency above the floor being claimed.

## [0.39.0] — 2026-08-11

### Fixed

- **`AGUIServer(service_specs=...)` is typed for the shapes it actually
  accepts.** The annotation said `Mapping[str, Any] | SpecSource | None` while
  the docstring on the same method documented handling a pre-built toolset.
  Passing one worked at runtime and `ty` flagged it, so consumers added a
  suppression on correct code — which trains them to suppress this class of
  error generally.

  **A runtime test could never have caught it**, and one already existed:
  constructing with a pre-built toolset was covered and passed against the
  broken annotation. `SpecToolset` satisfies a `runtime_checkable` `SpecSource`
  because `hasattr(x, "specs")` is true of a property, while failing
  assignability — so the structural check and the type checker disagreed, which
  is exactly how the defect survived. The guard added alongside runs `ty` over a
  consumer-shaped snippet.

  The two new protocols are declared structurally rather than importing
  drf-pydantic-ai's concrete classes, for the same reason `SpecSource` is
  duck-typed: that package arrives only with the optional `[spec-tools]` extra,
  so naming its types in a signature would force the dependency on every
  install.

### Changed

- **Upstream windows moved onto the releases where a `FilterSet` owns
  ordering** — `django-pydantic-agent>=0.13,<0.14`,
  `djangorestframework-mcp-server>=0.30,<0.31`,
  `djangorestframework-pydantic-ai>=0.16,<0.17`. No code change here; ordering
  reaches the model through the toolsets these packages build.

- **The `[harness]` window widened to `<0.19`, from a `<0.17` that had gone
  stale against a published 0.18.1.** The extra resolved to 0.16.x and could not
  combine with a project on the current harness. ⇒ *The third instance of
  published-and-unreachable in this stack, and the first a consumer spotted —
  from our own changelog wording, which makes the pattern legible from outside
  and leaving one open more expensive than the bump.*

## [0.38.0] — 2026-08-11

### Changed

- **`[drf-mcp]` now requires `djangorestframework-mcp-server>=0.29,<0.30`**
  (was `>=0.28,<0.29`), and the `django-pydantic-agent` floor moves to
  `>=0.12,<0.13`.

  **Both edits are needed, and neither works alone.** drf-mcp 0.29.0 was
  published-and-unreachable through this package's own extra; moving that
  ceiling alone still leaves the bridge's backing package pinned to a
  `django-pydantic-agent` whose `[drf-mcp]` extra caps at `<0.29`. The two
  ceilings are the same ceiling wearing different labels, so they move
  together.

  What 0.29.0 carries is a *default*, not a fix: drf-mcp's `MAX_PAGE_SIZE`
  drops from 500 to 100, so a `paginate=True` selector tool no longer
  advertises a `limit.maximum` five times its own dispatch default — a model
  reads `maximum` as a target, which is how an unconfigured deployment came to
  request 500 rows.

  No code changes; the suite passes unmodified at 100% coverage against
  drf-mcp 0.29.0 and django-pydantic-agent 0.12.0.

## [0.37.0] — 2026-08-11

### Changed

- **A skill can now keep its prompt on the server.** `SkillSpec.prompt` is
  optional; leave it unset and the catalog advertises only the name and label,
  with the client sending the bare `/name` token for the agent to resolve —
  from the harness `Skills` capability, or from your own instructions.

  **The catalog is a plain `GET`, so a prompt in it is public to anyone who
  can reach the endpoint and sits in the page for anyone who opens the source.**
  A skill is often where a project's internal workflow is written down most
  plainly, which made shipping it to the browser the wrong default. Setting
  `prompt` is still right for a user-facing convenience, or for one carrying
  `{placeholder}`s only the page can fill.

  Additive: `prompt` keeps working exactly as before when set, and the key is
  **omitted** rather than serialised as `null` when it is not.

## [0.36.0] — 2026-08-11

### Fixed

- **Stored conversations were served with the wrong key names, and a restored
  transcript lost every tool call and tool result.** `messages_to_jsonable`
  dumped the AG-UI message union by Python field name rather than by alias, so
  the thread endpoint returned `tool_calls` / `tool_call_id` / `encrypted_value`
  to a client reading the protocol's `toolCalls` / `toolCallId`. On reload an
  assistant turn that was nothing but tool calls rendered as nothing at all, and
  every tool result missed the card it belonged to. Prose survived, so the
  transcript looked thin rather than broken.

  **The reason it went unnoticed is worth more than the fix.** `ag_ui.core`
  sets `populate_by_name=True`, so decoding accepts either spelling: encode →
  store → decode → resume agreed with itself perfectly, and the suite asserted
  exactly that. **A round-trip proves agreement, not correctness** — two ends
  using the same non-wire spelling agree completely. The mismatch could only
  appear where another language read the JSON. The new tests assert the emitted
  **keys**.

  **The fix is two-sided.** Dumping by alias corrects new writes; rows already
  stored hold the old spelling, so `ThreadsView` now re-serialises on read
  instead of handing storage records straight out. Both eras come back on the
  wire shape and **no data migration is needed**.

- **A run that ends in error now persists the exchange.** Completion was covered
  by `on_complete` and a client disconnect by the stream guard, which left the
  third exit saving nothing at all: a failed run dropped the whole turn from the
  thread, including the user's own message. The partial exchange is now stored
  the way a cancelled one is, and audited at the run level.

### Changed

- **`django-pydantic-agent` floor raised to `>=0.11,<0.12`**, for
  `ToolFailurePolicy`. A tool that raises now fails its own call instead of the
  whole run: the model gets a result marked failed naming the tool, and the turn
  continues rather than ending in `RUN_ERROR` with everything else discarded.

  New `TOOL_FAILURE` settings block (and a `build_ag_ui_config(tool_failure=)`
  keyword): `ENABLED` defaults to `True` — the one policy here whose
  absent-settings answer is "on" — and `INCLUDE_DETAIL` defaults to `False`, so
  the exception's text does not reach the model or the browser rendering its
  answer. Your `AuditLogger` still receives the real exception.

  This changes behaviour for an existing project: a run that used to die on a
  raising tool now completes. Set `"TOOL_FAILURE": {"ENABLED": False}` to keep
  the old behaviour.

## [0.35.0] — 2026-08-10

### Changed

- **`[drf-mcp]` now requires `djangorestframework-mcp-server>=0.28,<0.29`**
  (was `>=0.27,<0.28`), and the `django-pydantic-agent` floor moves to
  `>=0.10,<0.11`.

  **The previous ceiling excluded a security release.** drf-mcp 0.28.0
  refuses an authenticated caller with no `pk` instead of collapsing every such
  caller onto the shared `"anonymous"` principal — where any two of them can
  present each other's sessions. This package, `django-pydantic-agent` and
  `django-admin-agent` all pinned `<0.28`, so the fix was **published and
  unreachable to the whole ecosystem**: the announcement reads as completion
  while every install keeps resolving the vulnerable version.

  **It reaches the bridge, not just the MCP endpoint.** `DRFMCPToolset` calls
  `list_tools` / `acall_tool`, so a project using `drf_mcp_server=` runs the
  same principal resolution the HTTP transport does — this is not an
  HTTP-only concern.

  **Found from the other end, by the extras-matrix check.** Bumping
  `django-admin-agent[mcp]` to `>=0.28` made it *unsatisfiable* against this
  package's `[drf-mcp]` at `<0.28` — the disjoint-window shape again, one layer
  down from the pair 0.34.0 fixed. The conflict was the symptom; the stuck
  security floor was the cause. ⇒ *a resolution conflict is worth reading as a
  question about which side is stale, not only as a pin to widen.*

  No code changes; the suite passes unmodified at 100% coverage.

## [0.34.0] — 2026-08-10

### Changed

- **`django-pydantic-agent` floor raised to `>=0.9,<0.10`.**

  **Not a routine bump — the previous ceiling excluded a fix aimed at this
  package.** dpa 0.9.0 moves its `[spec-tools]` and `[harness]` windows onto the
  ones used here; until this floor moves, that release is unreachable and the
  defect stands.

  **The defect it closes never raised an error.** A project asking for both
  packages' extras — `django-ag-ui[spec-tools]` alongside
  `django-pydantic-agent[spec-tools]` — resolved *successfully* by silently
  **downgrading django-ag-ui to 0.3.0** (0.17.0 for the `[harness]` pair). A
  resolver satisfies disjoint windows by walking the consumer back to a version
  whose pins overlap, and there is no version far enough back to be refused, so
  the install looked clean while shipping a transport from months earlier —
  behind the fail-open auth fix and the closed-by-default authentication flip.

  **Neither package was wrong alone**, and `django-ag-ui[spec-tools]` on its
  own was fine too, since dpa arrives here as a plain dependency with no extras.
  It took asking for both, which no per-package check does.

  Verified with both packages' full extras resolved together and the versions
  asserted: dpa 0.9.0 · PAI 0.15.0 · harness 0.16.0 · drf-mcp 0.27.0 ·
  drf-services 0.35.0. Suite green untouched at 361 tests.

## [0.33.1] — 2026-08-10

### Fixed

- **28 references to settings removed in 0.19.0**, across the README and eight
  doc pages — `TOOLSETS`, `CAPABILITIES`, `AGENT_FACTORY`, `PROVIDER`,
  `SERVICE_SPECS`, `CONVERSATION_STORE`, `ATTACHMENT_STORE`, `DRF_MCP_SERVER`.
  All of them are constructor arguments now, and setting any of the old keys
  raises `ImproperlyConfigured` — so the docs taught a configuration that fails
  at startup.

  **Two of them contradicted the snippet directly beneath them**: "`CAPABILITIES`
  takes dotted paths to zero-argument callables", followed by an example passing
  `capabilities=[…]` to `AGUIServer`. Dotted paths were removed wholesale; there
  is no `import_string` in this package.

- **There is no `ALLOW_ANONYMOUS` setting**, and there never was one that
  worked. It was documented as the default for
  `ModelConversationStore(allow_anonymous=)`, and nothing read it — not this
  package, not `django-pydantic-agent`.

  **It could not have worked.** *You* construct the store and pass it in, so
  there is no point at which this package could apply a settings value to it. A
  project that set the key got the `False` default and no indication otherwise.
  Documented now as what it is: a store constructor argument.

- **Two API cross-links pointed at the old package path** —
  `build_model` and `build_tool_catalog` moved to `django-pydantic-agent`, and
  the links still said `django_ag_ui`.

- **Said plainly that SSE stream resumability does not exist.** `resume/` and
  `fork/` seed a **new run** from a saved snapshot; they do not reattach to an
  interrupted stream. AG-UI has no such primitive — there is no `Last-Event-ID`
  replay and no way to rejoin a run in flight, so a client should treat a
  dropped stream as a lost run and offer resume as a deliberate action.

### Added

- **`make docs-check` now runs in CI**, and checks more than it did.

  **Its fence pattern matched only a bare ` ```python `,** so every fence
  titled ` ```python title="urls.py" ` was skipped — while the run still
  reported clean. Those are the copy-this-into-your-project examples.

  **It now binds each call's arguments** rather than only checking keyword
  names, which catches an argument passed positionally to a keyword-only
  parameter. That reads perfectly and a name-only check cannot see it, because
  the keyword was never written down.

- **Missing anchors now fail the docs build.** mkdocs reports them at `INFO`, so
  a link to a heading that moved survives a clean `--strict` build; two had
  accumulated exactly that way. `validation.anchors` is now `warn`, and CI runs
  `--strict`.

- **A test asserting every `__all__` name is actually bound**, checked against
  the source rather than the imported module — importing `pkg.thing` binds
  `thing` on `pkg`, so a runtime `hasattr` check passes while
  `from pkg import thing` hands back a module that is not callable.

## [0.33.0] — 2026-08-10

### Added

- **A `throttle` hook on the agent endpoint**, plus a cache-backed
  `FixedWindowThrottle` reference implementation.

  ```python
  from django_ag_ui import AGUIServer, FixedWindowThrottle

  AGUIServer(registry, throttle=FixedWindowThrottle(max_runs=20, per_seconds=60))
  ```

  One method — `consume(request) -> int | None` — returning the suggested
  `Retry-After` in seconds, or `None` to allow the run. A refusal is `429` with
  a `Retry-After` header.

  **Applied to the agent endpoint only.** It is the one route that costs a
  model call per request; the catalogs and the thread drawer are cheap reads and
  keep sharing the auth seam instead.

  **It runs after authentication**, so a limiter can key on the acting user
  rather than only an IP — including a user established by a `get_user` hook —
  and **before** the body is parsed, so a throttled request costs nothing beyond
  the auth it already did. A request that was going to be `401` never spends
  quota.

  **One method, not check-then-commit.** `consume` is the gate *and* the
  bookkeeping update, because "check, then commit" races under exactly the
  concurrency a limiter exists for.

  **`consume` is synchronous**, run off the event loop so it may touch the
  cache or the ORM directly. An `async def consume` is **refused at
  construction**: awaiting it silently would make every request a `429` whose
  `Retry-After` is a coroutine, so the endpoint would look rate-limited rather
  than misconfigured. Same call, same reasoning as the MCP permission and
  rate-limit hooks.

  The contract mirrors `djangorestframework-mcp-server`'s `MCPRateLimit`, so a
  project protecting both transports writes one kind of limiter.

## [0.32.0] — 2026-08-10

### Added

- **`model_for_request` / `instructions_for_request`** — two narrow
  `(request) -> value` hooks on `AGUIServer` / `DjangoAGUIView` for the
  per-tenant model and the per-tenant system prompt.

  ```python
  AGUIServer(registry, model_for_request=lambda request: request.tenant.model)
  ```

  A model string goes through the same `API_KEY` / `provider=` resolution the
  configured model does, so a hook returning `"anthropic:…"` behaves like the
  setting rather than falling back to environment inference.

  **Narrow on purpose, and the reason is the agent reuse below rather than
  ergonomics.** A hook handed the whole request could vary the agent on anything
  it read off one, and that is not a set anyone can enumerate — so a reused agent
  behind it is either impossible to justify or wrong for the second tenant, and
  the second failure is silent. Two named axes can be reasoned about.

  They also sidestep the `agent_factory=` cliff: supplying a factory turns off
  the drf-mcp bridge, the spec capability, step persistence, the attachment
  toolset, `MODEL_SETTINGS`, `RETRIES`, `toolsets` and `capabilities` in one go.
  Varying the model per tenant should not cost all of that.

### Changed

- **The agent is built once per endpoint and reused by every run**, instead of
  being rebuilt per request. Rebuilding meant re-deriving a JSON Schema for
  every registered tool on every call — the most expensive thing the endpoint
  did, repeated to produce a byte-identical result.

  **What made the rebuild look unavoidable was that the agent carried
  request-shaped things.** It no longer does: the drf-mcp toolset, the
  `read_attachment` toolset, the `StepPersistence` capability and the per-run
  model / instructions all ride the **run** now, through pydantic-ai's own
  per-run `toolsets` / `capabilities` / `model` / `instructions`. What stays on
  the agent is exactly what the constructor fixed, which is what makes the reuse
  provable rather than merely plausible.

  **One thing had to move upstream first: the client IP.** It was closed over
  when the agent was built, so a reused agent would have stamped every audit
  record with the IP of whoever arrived first — well-formed records, wrong
  provenance, nothing to notice it by. It now rides `AgentDeps.ip_address`,
  which is why this release requires **`django-pydantic-agent>=0.8`**.

  Instructions are deliberately **absent** from the agent and supplied per
  run. Pydantic-AI treats per-run instructions as *additional* to the agent's,
  which is exactly a replacement when the agent carries none — and baking them in
  would have made `instructions_for_request` either impossible or a cache key,
  which a project can vary per user and so would never hit.

  No API changes. An `agent_factory=` is likewise called once; it takes no
  request and never did.

- **`django-pydantic-agent` floor raised to `>=0.8,<0.9`.**

## [0.31.0] — 2026-08-10

### Changed — BREAKING

- **`require_authenticated` now defaults to `True`.** Every endpoint this
  package mounts — the agent endpoint, the tool and skill catalogs, the thread
  drawer, the attachment routes, transcription, and the run index — refuses an
  anonymous request with `401` unless told otherwise.

  **Deployments currently serving anonymous runs will get 401s until they opt
  in.** The one-line migration:

  ```python
  AGUIServer(registry, require_authenticated=False)  # was the old default
  ```

  Passing it to `AGUIServer` waives the requirement across the whole mount, the
  same way passing `True` used to lock it down. The individual view classes take
  the same argument.

  **Why break it.** Server-side tools act as `request.user`. With the old
  default, a project that mounted the endpoint and configured nothing had an
  agent any visitor could drive — and an endpoint that *looks* configured is the
  failure mode worth breaking a release over, because nothing about it is
  visible from the outside. Refusing the request is the only state an operator
  cannot miss.

### Added

- **A construction-time warning for the CSRF configuration nothing else can
  see.** Building an endpoint that leaves `csrf_exempt` unstated *and* supplies
  no `get_user` hook now emits a `RuntimeWarning`.

  **This is the deployment the `require_authenticated` default cannot
  reach.** That default refuses anonymous callers, which is the whole of the
  protection when nobody is logged in. It says nothing about the case where
  callers *are* authenticated — by session cookie, through Django's auth
  middleware — and the endpoint is CSRF-exempt. There, any third-party page can
  drive the agent as the logged-in user, and every request looks perfectly
  authenticated from the inside.

  **The unstated state is the signal, not the value.** `csrf_exempt=True` is
  a defensible choice — it is right for Bearer / API-key clients, where CSRF
  does not apply — so warning on the value would fire on a correct
  configuration with no way to say so, which is how a project learns to filter
  the warning. Any of three answers silences it: `csrf_exempt=False` (cookie
  auth, CSRF enforced), `csrf_exempt=True` (deliberately exempt), or a
  `get_user` hook (the request carries its own credential).

  `csrf_exempt` accordingly accepts `None` (the new default, meaning *unstated*)
  as well as `True` / `False`. Unstated still resolves to exempt, so the
  attribute Django's `CsrfViewMiddleware` reads is unchanged.

- **A `Security defaults` section in the README** covering all three: the
  anonymous refusal, establishing the acting user with `get_user`, and the
  CSRF/cookie trade-off. The material existed only as a `DjangoAGUIView`
  docstring, which is not where anyone evaluating the package looks.

## [0.30.0] — 2026-08-10

### Added

- **`service_specs=` accepts an already-built `SpecToolset` or
  `SpecCapability`**, not just a mapping or a `SpecRegistry`.

  **The two escape hatches used to cost each other.** `service_specs=` could
  pass only the mapping, so a project needing any `SpecToolset` knob —
  `max_page_size`, an `exception_map`, a `build_context` override, or
  `require_permissions=False` while migrating — had to abandon it for
  `capabilities=`. That path is not wired into the tool catalog, so its
  tool-call cards render unlabelled. Taking the powerful form meant losing the
  labels.

  **Now it doesn't.** The endpoint attaches the object as-is *and* extracts
  its `specs` for the tool catalog and the tool-name dedup, so the powerful form
  and the labelled form are the same form.

  **A pre-built toolset is not filtered.** For a mapping, a tool name the
  `@tool` registry already defines is dropped in the registry's favour; that
  cannot apply to an object the consumer built, so a collision is **refused at
  construction**. Left alone, pydantic-ai raises `UserError` for the duplicate
  *mid-run*, long after the catalog looked clean.

  **Nor is it re-checked.** Its constructor already ran the
  `permission_classes` check and may have been given `require_permissions=False`
  on purpose — which is the entire reason for accepting one. Re-validating on
  arrival would take that decision back and leave no route to it.

### Changed

- **`[spec-tools]` requires `djangorestframework-pydantic-ai>=0.15`**, for
  `SpecToolset.specs` — the synchronous enumeration this needs to feed a
  pre-built toolset's names into the catalog and the dedup pass.

## [0.29.0] — 2026-08-10

### Changed — BREAKING for `service_specs=`

- **`AGUIServer(service_specs=…)` now refuses a spec with no
  `permission_classes`**, raising `ImproperlyConfigured` at construction and
  naming every offender at once.

  `permission_classes=None` means *inherit* over HTTP — the viewset's own
  classes, then DRF's `DEFAULT_PERMISSION_CLASSES`. A spec dispatched off HTTP
  has neither, so one that is correctly guarded behind a viewset, with passing
  HTTP tests, was **callable by whatever the model decided to call**. Set
  `spec.permission_classes` on each.

  **The check is upstream (`djangorestframework-pydantic-ai` 0.13); what this
  release adds is *when*.** This transport builds its spec capability **per
  request** — it needs the request-scoped name set for tool dedup — so the
  upstream refusal alone would surface as a 500 on the first agent call rather
  than as a failure to start. An operator reading a traceback in `urls.py` is in
  a different situation from one reading it in Sentry a week later.

  Constructing a `DjangoAGUIView` directly still fails per request. That is
  the un-documented path; the general fix is for the view to stop rebuilding the
  capability every request, which is a larger change to the construction seam.

  **Migrating a registry too large to guard in one commit?** Attach the
  capability yourself instead of using `service_specs=` — it is the only place
  PAI's `require_permissions=False` is reachable:
  `AGUIServer(registry, capabilities=[SpecCapability(SPECS,
  require_permissions=False)])`. That path skips `service_specs=`'s
  tool-catalog registration, so tool-call cards render unlabelled. A migration
  step, not a destination.

- **List tools advertise `ordering`, not `order`** (PAI 0.13), and only where
  the toolset declares `ordering_fields`. **The `service_specs=` example in
  `docs/configuration.md` would itself have raised** — its two specs carried no
  `permission_classes`. Fixed, along with a stale claim in the same paragraph
  that the acting user is bound from `request`; it comes from the run's `deps`,
  which is what lets one built agent serve many runs.

### Changed

- **Floors raised**: `django-pydantic-agent>=0.7`, `[spec-tools]` to
  `djangorestframework-pydantic-ai>=0.13`, `[drf-mcp]` to
  `djangorestframework-mcp-server>=0.27`.

  **The drf-mcp move is what makes the pair installable.** PAI 0.13 requires
  `djangorestframework-services>=0.35,<0.36` while drf-mcp 0.26 required
  `>=0.34.0,<0.35` — disjoint, so `django-ag-ui[drf-mcp,spec-tools]` **could not
  resolve at all**. drf-mcp 0.27.0 moves its window to 0.35.

- **`[harness]` now requires `pydantic-ai-harness[code-mode]>=0.13`** (was
  `>=0.12`), and every `SlidingWindow` reference here is now
  `SlidingWindowCompaction`. harness 0.13 renamed the strategy and kept the old
  spelling as a deprecated alias that warns on import and is slated for removal.

  **A raised floor rather than a compat shim**, because the two spellings
  never overlap: `SlidingWindowCompaction` does not exist on 0.12, so no single
  import works across the old `>=0.12,<0.17` range. Nothing in this package
  constructs a harness capability — the consumer does — so the floor costs a
  version that only the deprecated name could reach, and buys one honest
  spelling in the docs and tests.

  **The package never imported the alias.** The only non-test occurrence was
  a docstring example on `CompactionObserver`, which is why the
  `HarnessDeprecationWarning` showed up in this repo's own test runs and never
  in a consumer's — the floor raise is the tidy-up, not a fix for anything
  consumers were hitting.

## [0.28.2] — 2026-08-10

### Security

- **`[drf-mcp]` now requires `djangorestframework-mcp-server>=0.26`** (was
  `>=0.25,<0.26`), which closes a fail-open authentication defect. The old
  exclusive ceiling *excluded* the fix, so installing this extra resolved to the
  vulnerable release.

  **The bridge is in the blast radius, not just the HTTP transport.** The
  `[drf-mcp]` toolset calls `MCPServer.list_tools` / `acall_tool` in process, so
  it runs the same permission and listing checks — and those were the sites that
  failed open. A project whose `MCPPermission.has_permission` or `is_listable`
  was written `async def` got back an un-awaited coroutine, which is truthy and
  never `None`, so **every binding was listed and every call granted**, to the
  agent as much as to an HTTP client. Upstream now raises `ImproperlyConfigured`
  naming the offending class, and sweeps the same shape across the auth backend,
  rate limiters, and the sync transport's session store.

  No code changes here — this package supplies none of those hooks. A project
  that does write one `async def` will see a loud refusal where there was a
  silent yes.

## [0.28.1] — 2026-08-08

### Changed

- **`[harness]` now accepts `pydantic-ai-harness[code-mode]>=0.12,<0.17`** (was
  `<0.13`). A widened ceiling rather than a raised floor, because nothing in this
  package constructs a harness capability — the consumer does, and
  `CompactionObserver` reads only `.messages` off the request context either
  side of the delegated call. That surface is unchanged across 0.12–0.16, so
  every pairing in the range genuinely works.

  **harness 0.13 renamed `SlidingWindow` to `SlidingWindowCompaction`**,
  keeping the old name as a deprecated alias. The docs keep using
  `SlidingWindow` because it is the only spelling that imports across the whole
  accepted range — `SlidingWindowCompaction` does not exist on 0.12. Pin harness
  to `>=0.13` in your own project to use the new name warning-free.

  **The upgrade broke only the tests, and for a reason worth recording.** Two
  hand-rolled `_RequestContext` doubles here carried nothing but `messages`;
  harness 0.13 started reading `model` off the context to notice a capability
  swapping the model mid-run, and the doubles fell over. They were replaced with
  the genuine `pydantic_ai.models.ModelRequestContext`, which costs four
  keywords to build and cannot drift from the contract it stands for.

## [0.28.0] — 2026-08-07

### Changed

- **Floors raised across the drf chain**: `django-pydantic-agent>=0.6`,
  `[drf-mcp]` → `djangorestframework-mcp-server>=0.25`, `[spec-tools]` →
  `djangorestframework-pydantic-ai>=0.12`. Dev-group pins move in lockstep with
  the extras they back.

  **Floors rather than widened ceilings**, because drf-mcp 0.25 changes
  behaviour rather than adding surface: an unguarded tool now *raises* at
  registration instead of warning, and a request with no `Mcp-Session-Id`
  returns `400` rather than `404`. Admitting 0.24 alongside 0.25 is a pairing
  that resolves cleanly and behaves differently — which no resolver can see.

  **It arrived as an import failure, not a test failure.** Three bridge
  fixture servers here registered tools with no permissions and stopped
  collecting outright. They now declare `AllowAny` explicitly — the honest form
  for a fixture. Consumers upgrading should expect the same shape;
  `REST_FRAMEWORK_MCP['REQUIRE_TOOL_PERMISSIONS'] = False` is the migration
  hatch.

### Security

- **`cryptography` 48.0.1 → 50.0.0** (HIGH — PKCS#7 `EnvelopedData` decryption
  exposing a Bleichenbacher oracle), **`pyasn1` 0.6.3 → 0.6.4** (HIGH), and
  **`pymdown-extensions` → 11.0.1** (MEDIUM — path traversal in the `b64`
  extension). All three open advisories on this repo are closed.

- **Tested against Django 6.1**, with the lock moved to `djangorestframework>=3.18`.
  Django 6.1 removed `django.utils.cache.cc_delim_re`, which DRF 3.17.x
  imports at module level, so that pairing fails at `import rest_framework`.

## [0.27.1] — 2026-08-02

### Changed

- **Extra floors raised to `djangorestframework-mcp-server>=0.24.1` and
  `djangorestframework-pydantic-ai>=0.11.1`.**

  These are **floor** moves, not ceiling widenings — the previous ranges already
  admitted the patched releases, so nothing was unresolvable. What they did not
  do is *guarantee* them, and the versions below the new floor carry an
  authorization bypass in their transitive `djangorestframework-services`
  dependency: nested target resolution built its kwarg pool without stripping the
  reserved dispatcher seeds, so a caller-supplied `user` key outranked the
  authenticated one in the pool that decides which row gets mutated and which set
  gets bulk-deleted. Fixed in drf-services 0.33.0.

  A version pair that resolves cleanly and leaves the bypass live is exactly
  what a resolver cannot see, which is why the floor moves rather than the
  ceiling. Installing this extra now gets the fix, rather than merely permitting
  it.

  No source changes; the full suite passes against the updated chain untouched.

## [0.27.0] — 2026-07-31

### Changed

- **Ceilings raised across the drf chain:** drf-mcp-server to `<0.25` (was
  `<0.22`), djangorestframework-pydantic-ai to `<0.12` (was `<0.11`), and
  **django-pydantic-agent to `>=0.5,<0.6`** (was `>=0.4,<0.5`).

  **This closes a live install conflict rather than refreshing stale pins.**
  drf-mcp 0.24.0 requires drf-services `>=0.32` while PAI `<0.11` required
  `<0.30`, so the `[drf-mcp]` and `[spec-tools]` extras had become **mutually
  unsatisfiable at their new versions** — masked only by ceilings old enough to
  hold both at earlier releases. The chain moved upstream-first: PAI 0.11.0 →
  django-pydantic-agent 0.5.0 → here.

  **The dpa floor is `>=0.5`, not `>=0.4`, on purpose.** 0.5.0 changes how an
  unknown drf-mcp tool is reported: drf-mcp moved that condition from `-32004`
  to `-32602` in 0.24.0 (matching the MCP spec's worked example), which made it
  indistinguishable from malformed arguments, so the bridge now answers both
  with `ModelRetry` instead of ending the run. Admitting dpa 0.4.x alongside
  drf-mcp 0.24 would pair the new error code with a bridge that still treats it
  as fatal — a combination that resolves cleanly and behaves wrongly.

  Nothing in this package needed adaptation: its drf-mcp surface is passing the
  server object through to that bridge, which is where the change lives. Doc
  snippets were re-checked against the upgraded packages (`make docs-check`).

## [0.26.3] — 2026-07-30

### Changed

- **`[drf-mcp]` → `djangorestframework-mcp-server>=0.17,<0.22`**, taking in both
  0.20.0 and 0.21.0. Two consumer-reported blockers, neither of which touches
  this transport:
  - **0.21.0** — `DjangoOAuthToolkitBackend` rejected every bearer token once a
    resource URL was configured. Audience enforcement read a `resource` field
    that DOT's `AccessToken` does not have, so it could never succeed;
    enforcement is now the separate `ENFORCE_AUDIENCE`, default off.
  - **0.20.0** — dynamically registered clients could not be issued an ID token
    (`Application.algorithm` was never set), so the token endpoint 500'd whenever
    the advertised `openid` scope was requested.

  Both are confined to drf-mcp's OAuth surface. The bridge consumes `MCPServer`
  in-process and never constructs an auth backend, so no adaptation was needed —
  verified with the lock updated to 0.21.0 and the suite green.

  0.20.0 also added `UndescribedToolWarning`, which the bridge fixtures trip by
  registering throwaway tools; filtered in `pyproject.toml`.

## [0.26.2] — 2026-07-29

### Changed

- **`[drf-mcp]` → `djangorestframework-mcp-server>=0.17,<0.20`**, so 0.19.0 is
  installable. That release fixes dynamic client registration, which issued
  credentials that could never authenticate: `token_endpoint_auth_method` was
  not modelled, so every registration silently became a confidential client, and
  the `client_secret` handed back was the stored PBKDF2 digest rather than the
  secret. Both are confined to drf-mcp's `contrib.oauth` — the bridge this
  extra backs consumes `MCPServer`, which did not change, so the widening is
  purely a ceiling lift and this transport's own behaviour is unaffected.

  Verified rather than assumed: the suite runs green against 0.19.0 with the
  lock updated.

## [0.26.1] — 2026-07-29

### Changed

- **Widened the two agent-tool integration pins**, matching
  `django-pydantic-agent` 0.4.2, so the current majors of both backing packages
  are installable:
  - `[spec-tools]` → `djangorestframework-pydantic-ai>=0.9,<0.11`. 0.10.0 adds
    `SpecToolset(host=…)`, the origin that makes DRF's `FileField` /
    `Hyperlinked*` fields render absolute URLs off the HTTP path. Nothing here
    uses it — the widening is what lets a *consumer* pass it.
  - `[drf-mcp]` → `djangorestframework-mcp-server>=0.17,<0.19`. 0.18.0 fixes two
    reported crashes: serializer-context providers called positionally
    (`TypeError` for any provider not leading with `view, request`) and the
    missing DRF baseline context (`KeyError: 'request'`). Its one deliberate
    break — a provider whose first two parameters are named something other than
    `view` / `request` now raises — applies to *user* provider signatures, not to
    anything this package calls.

  The floors stay at `0.9` / `0.17`: neither integration uses new API, so both
  ranges are honestly satisfiable, and a project already pinned to an older
  release isn't forced forward.

## [0.26.0] — 2026-07-28

### Added

- **`CompactionObserver` — tell the client when history was compacted.**
  Compaction is deliberately invisible upstream: it runs inside
  `before_model_request`, mutates the message list, and **emits nothing**. Right
  for the model, wrong for a person watching a long run, who sees earlier turns
  quietly stop informing the answers with no explanation. Wrapping the capability
  is the seam for saying so:

  ```python
  capabilities = [CompactionObserver(SlidingWindow(max_messages=80, keep_messages=40))]
  ```

  Opt-in by construction — pass the strategy unwrapped and nothing is emitted.
  - **The compaction itself is untouched.** `CompactionObserver` subclasses
    pydantic-ai's `WrapperCapability` and overrides one hook, so ordering,
    deferral and hook introspection all delegate to the wrapped capability.
    A hand-rolled proxy would have silently dropped those.
  - **The wire stays vanilla AG-UI.** Each firing emits a standard
    `ACTIVITY_SNAPSHOT` with `activityType: "compaction"` (exported as
    `COMPACTION_ACTIVITY_TYPE`) and `content` carrying `removed` / `before` /
    `after` — not a `CUSTOM` event, so any AG-UI client can render it and ours
    is not privileged. Handle it with `@ag-ui/client`'s
    `onActivitySnapshotEvent`.
  - **Placed where a reader wants it**: interleaved immediately *before* the
    events of the turn that ran with the shortened history, with a fresh
    `messageId` per firing — a compaction is a distinct occurrence, not a
    mutation of a previous one.
  - **What it does not detect**, stated plainly: detection is a message-count
    comparison across the wrapped call, because that is all the upstream
    contract exposes. A strategy that rewrites history *without* shortening it
    does not register — matching what the indicator claims (turns were dropped)
    rather than over-promising a general "history changed" signal.
  - **Per-run, not per-instance.** The observer records into a `ContextVar`. A
    consumer builds the capability once at configuration time and the same
    instance serves every request, so instance state would interleave concurrent
    runs into each other's transcripts.

### Documentation

- **New page: [Compaction & skills](compaction.md)** — adopting the harness
  `compaction` and `Skills` capabilities through the `CAPABILITIES` seam (pure
  composition, no code here), then the indicator above. Strategy-by-strategy
  guidance lives in django-pydantic-agent's integrations guide, where the seam
  itself is documented.

## [0.25.0] — 2026-07-28

### Changed

- **`[harness]` now requires `pydantic-ai-harness>=0.12,<0.13`** (was `>=0.7,<0.8`)
  and **`django-pydantic-agent>=0.4,<0.5`** (was `>=0.3,<0.4`). The harness ceiling
  had gone five minors stale, which also gated
  [`pydantic_ai_harness.skills`](https://github.com/pydantic/pydantic-ai-harness/pull/396) —
  it does not exist below 0.11.
- **The resume / fork path needed the substrate fix that came with it.** Harness's
  `StepStore` protocol gained `latest_snapshot(*, run_id, include_interrupted=False)`
  and its `continue_run()` passes the new argument, so `resume/<run_id>/` raised
  `TypeError: latest_snapshot() got an unexpected keyword argument` under 0.12
  until `DefaultStepStore` was adapted (django-pydantic-agent 0.4.0, which adds a
  `state` column and **migration `0002`** — run `migrate` when upgrading).
  **This package's resume tests are what surfaced the break**; the substrate's own
  suite could not see it, because it calls `latest_snapshot()` directly rather
  than through the harness helper that drives the protocol.
- **`GET runs/`'s `continuable` flag still means what it says.** It is computed
  from `latest_snapshot(run_id=…)` precisely because that is the call `resume`
  makes, and both now default to `include_interrupted=False` — so a run reported
  continuable is still exactly a run `resume` would find a snapshot for. Had the
  new argument defaulted the other way upstream, the flag would have started
  lying about interrupted-only runs rather than failing loudly.
- `StepPersistence`'s constructor is unchanged at 0.12, so the capability wiring
  needed no adaptation.
- **Raise the drf-chain ceilings: `[drf-mcp]` → `djangorestframework-mcp-server>=0.17,<0.18`
  (was `>=0.15,<0.16`) and `[spec-tools]` → `djangorestframework-pydantic-ai>=0.9,<0.10`
  (was `>=0.8,<0.9`).** The MCP ceiling had gone stale a wave earlier — drf-mcp
  0.16.0 (MCP Apps) was already excluded — so two upstream releases were
  unreachable from here rather than one. **No adaptation was needed**, which the
  three relevant upstream changes explain:
  - **MCP Apps (drf-mcp 0.16.0)** adds `ui://` resources and `_meta.ui` links on
    tool definitions. The bridge reads `name` / `description` / `inputSchema` /
    `outputSchema` / `annotations` off `tools/list` and ignores `_meta`, so the
    addition is inert here. The resource-encoding fix in the same release (non-JSON
    resource bodies no longer come back as quoted JSON string literals) touches
    the resource surface, which this bridge does not use — it calls tools only.
  - **The shared `UrlKwarg` / `QueryParam` (drf-mcp 0.17.0, PAI 0.9.0)** are
    re-exported from `djangorestframework-services` rather than defined locally,
    behind permanently preserved import paths. Neither is imported here. PAI's
    switch from `ValueError` to `ImproperlyConfigured` for a bad channel
    declaration is likewise unreachable: `SpecCapability` is constructed with a
    spec mapping and no channel registrations.
  - **`InputRequired` enforcement (drf-services 0.28)** makes a missing
    marked-required input raise `ServiceValidationError` at dispatch. Over the
    MCP bridge that already arrives as an `isError` result with
    `type == "validation_error"`, which `call_tool` maps to `ModelRetry` — so a
    spec adopting the marker gets a model-correctable failure through this path
    with no change here.

## [0.24.0] — 2026-07-27

### Added

- **Every run is given typed dependencies.** The endpoint now builds an
  `AgentDeps(user=request.user)` per run and passes it to the agent, so tools,
  toolsets and capabilities read request-scoped values off `RunContext.deps` —
  pydantic-ai's own seam — instead of the agent closing over the request:

  ```python
  @tool(registry)
  def whoami(ctx: RunContext[AgentDeps]) -> str:
      """Report the acting user."""
      return str(ctx.deps.user)
  ```

  - **Spec tools bind the user natively.** `SpecToolset`'s default extractor
    reads `ctx.deps.user`; this package used to override it with a closure,
    purely because deps were `None`.
  - **AG-UI `state` now lands somewhere.** `AgentDeps` satisfies pydantic-ai's
    `StateHandler` protocol, so a run's `RunAgentInput.state` is validated into
    `deps.state` rather than dropped with a `UserWarning`. Emitting state back
    is a tool's job — see the new [Shared state](https://artui.github.io/django-ag-ui/shared-state/)
    guide.
  - **It is the precondition for reusing a built agent.** A capability that
    closes over a request can only serve that request, which is why the agent
    (and every tool's JSON schema) is rebuilt on each call today. Nothing about
    that caching changes here; this removes the blocker.
  - A request served without Django's auth middleware has no `user` attribute
    at all — that is an anonymous run (`deps.user is None`), matching what
    `materialize_request_user` already does, not an `AttributeError`.

- **`deps_factory` — supply the run's `AgentDeps` yourself.** A
  `request -> AgentDeps` callable on `AGUIServer` / `DjangoAGUIView` replacing
  the default, which binds only the acting user.
  - **This closes a gap the previous release opened.** Typed deps shipped, but
    the endpoint constructed `AgentDeps(user=request.user)` itself with no hook,
    so a project could not carry its own per-run context — and, specifically,
    **could not have AG-UI's inbound shared state validated**, since pydantic-ai
    validates it against `type(deps.state)` and that requires the deps to arrive
    pre-seeded with a model instance. Now:
    `deps_factory=lambda request: AgentDeps(user=request.user, state=DocumentState())`.
  - Subclass `AgentDeps` to carry anything else per run (a tenant, a
    feature-flag snapshot); whatever the factory returns reaches every tool,
    toolset and capability as `ctx.deps`.

### Changed

- **`django-pydantic-agent` floor raised to `>=0.3,<0.4`** — `AgentDeps` and the
  request-free `build_spec_capability` come from there.
- **`AgentSession(...)` now requires a keyword-only `deps`.** Deliberately
  required rather than defaulted: a forgotten `deps` would mean spec tools
  silently acting as nobody. Only affects code constructing `AgentSession`
  directly; going through `DjangoAGUIView` / `AGUIServer` needs no change.

### Documentation

- **New [Shared state](https://artui.github.io/django-ag-ui/shared-state/) guide.**
  AG-UI's state channel works end to end and needed **no package code** — a tool
  reads `ctx.deps.state` and writes back by returning a `StateSnapshotEvent` as
  `ToolReturn` metadata, which pydantic-ai's adapter streams verbatim. The guide
  is the recipe joining the two ends, plus when to prefer a *tool* instead: a
  tool call is visible in the transcript and can be gated by a confirmation
  card, which state events cannot.
  - Writing it surfaced the missing `deps_factory` seam (above) — without which
    inbound state could not be validated into a model at all. The guide shows
    the validated shape rather than a workaround.

- **CI now checks doc snippets against the *installed* packages** —
  `make docs-check` / `scripts/check_docs_snippets.py`, wired into the docs job.
  Every Python fence in `docs/` and `README.md` must parse, every
  `from X import Y` must resolve, and every keyword argument at a resolvable
  call must exist in the real signature.
  - **It closes the one gap the other gates share**: ruff, `ty` and
    `mkdocs --strict` all stop at this package's boundary, so nothing checked a
    claim about a *dependency's* API — where drift is likeliest, since the
    dependency moves on its own schedule and no test imports the snippet.
  - **A module the reader is meant to own is told apart from one that moved** by
    whether its *root package* is installed, not by a name list and not by
    "the import failed". `myproject.agent` is a placeholder; a dependency
    submodule that has been relocated is a failure — which is the shape of a
    real, boot-breaking defect found in these docs before.
  - Verified against known-bad snippets, not just a clean run: a moved
    dependency module, a bad keyword on one of our types, and a bad keyword on a
    dependency's type are each caught.
  - Limits, stated so nobody over-trusts it: it does not execute snippets or
    check semantics, and **it cannot see non-Python fences** — a JavaScript
    example remains a matter for review.

## [0.23.0] — 2026-07-27

### Added

- **`GET runs/` — the discovery half of resume/fork.** Mounted alongside
  `resume/<run_id>/` and `fork/<run_id>/` whenever a `step_store` is configured,
  the same way `threads/` mounts with a conversation store.

  Both existing endpoints address a run **by id**, so on their own a client can
  only continue a run whose id it still holds — which rules out resuming after a
  page reload or from another device, most of what durable step persistence is
  for. `list_runs()` was already implemented on the store; nothing exposed it.

  Each row carries `run_id`, `thread_id`, `parent_run_id`, `started_at` and
  **`continuable`** — whether the run has a snapshot to seed from, answered by
  making the same `latest_snapshot` call `resume` itself makes rather than
  inferring it from event counts. A run that never reached a provider-valid
  boundary has no snapshot, so resuming it would start from nothing: a client
  should offer the action only where `continuable` is true and treat the rest as
  informational. `parent_run_id` exposes fork lineage so a UI can show a branch
  rather than listing near-identical transcripts.

  Owner-scoped by the store, and nothing on the wire names an owner — another
  user's runs are simply absent, never a `403` that would confirm the id exists.
  Carries the same authentication seam as every other mounted view, and
  authorization runs **before** the store is built, so a denied request never
  reaches the database.

## [0.22.0] — 2026-07-27

### Added

- **`AGUIServer(service_specs=…)` accepts a `SpecRegistry`** as well as a
  `name -> spec` mapping (`djangorestframework-services` 0.27+). A project
  exposing the same specs over this endpoint *and* an MCP server *and* HTTP views
  declares them once in the registry; each transport reads that one source
  instead of repeating the list. A filtered view (`by_tag` / `subset`) is itself
  a registry, so two endpoints can be given different projections with no shared
  state.
  - **Normalised once, at construction**, into a plain dict — which is the whole
    design. Three things downstream consume this value, and a registry reaching
    any of them unresolved fails differently: `build_tool_catalog` calls
    `.items()` (`AttributeError`), and the view's tool-name reservation
    *iterates* it — a registry yields `RegisteredSpec` records rather than name
    strings, which would fill the collision set with dataclasses and **silently**
    stop detecting duplicate tool names between the `@tool` registry, the drf-mcp
    bridge and the spec tools. Resolving at the entry point means nothing
    downstream changes.
  - The mapping is **copied**, so a caller mutating theirs afterwards no longer
    leaks into a configured server.

### Changed

- **Dependency pins advance together**: `django-pydantic-agent` `>=0.2,<0.3`
  (for `resolve_spec_mapping` / `SpecSource`), `[spec-tools]`
  `djangorestframework-pydantic-ai>=0.8,<0.9`, `[drf-mcp]`
  `djangorestframework-mcp-server>=0.15,<0.16`. The last two are not optional
  housekeeping: drf-mcp 0.12 capped drf-services at `<0.26` while PAI 0.8
  requires `>=0.27`, so raising one without the other leaves the two extras
  mutually uninstallable.

### Fixed

- **The persistence docs pointed at a module that no longer exists.** Four pages
  told readers to add `"django_ag_ui.contrib.store"` to `INSTALLED_APPS` and to
  import `DefaultConversationStore` / `DefaultAttachmentStore` /
  `DefaultStepStore` from it. That app moved to
  `django_pydantic_agent.contrib.store` in 0.21.0's extraction and the docs were
  not updated, so following them raised `ModuleNotFoundError` at startup. All
  references repointed.

### Documentation

- **The `service_specs=` reference was three ways stale.** It described the
  argument as "a dotted path" — `import_string` was removed package-wide in
  0.19.0, and the value has been the mapping itself since. Its example built
  `SelectorSpec(serializer=…, queryset=…)`, and neither is a field (nor was the
  required `kind` present), so the snippet raised `TypeError` as written. And it
  credited `SpecCapability` with emitting the spec conventions, which moved onto
  `SpecToolset.get_instructions()` in PAI 0.6.0 — the capability delegates so the
  block reaches the prompt exactly once. All three corrected, plus a section on
  declaring specs once across transports.
- A snippet in the `agent_factory=` section put a bare `...` after a keyword
  argument, which is a `SyntaxError` — so it could not be copied, *and* it made
  the whole fence invisible to doc-checking tooling. That is how the broken
  `SelectorSpec` example above survived in the same file.

## [0.21.0] — 2026-07-23

### Changed

- **The agent-host substrate now lives in
  [`django-pydantic-agent`](https://github.com/Artui/django-pydantic-agent)**, a new
  settings-agnostic package this release depends on. Agent construction, the tool
  registry, toolset/capability composition, audit, the tool guard, user resolution,
  the storage contracts and the reference store models moved there; this package
  keeps the AG-UI transport — the view, the SSE stream, `AGUIServer.urls`, the
  browser-facing sub-views, skills and transcription. It is the lift-down that lets
  a second transport share one substrate.

  **The public surface is unchanged**: every moved symbol is **permanently
  re-exported**, so `from django_ag_ui import ToolRegistry` (and friends) keeps
  working and downstream projects need only a version bump.

### Breaking

- **`INSTALLED_APPS`**: the reference store app moved — replace
  `"django_ag_ui.contrib.store"` with `"django_pydantic_agent.contrib.store"`.
- **The model stores no longer read `DJANGO_AG_UI["ALLOW_ANONYMOUS"]`.** A
  settings-agnostic substrate cannot read a transport's settings key, so pass
  `allow_anonymous=True` to the store constructor instead.
- **`Conversation.messages` holds JSON-serialisable records, not `ag_ui` `Message`
  objects.** The substrate persists transport-owned records verbatim (client
  message ids survive untouched) and the AG-UI wire shape is converted at this
  package's boundary. Code that read `message.content` off a loaded conversation
  now reads `message["content"]`; `messages_to_jsonable` / `messages_from_jsonable`
  live in `django_ag_ui.persistence.utils`.
- The attachment toolset's internal id is now `django-pydantic-agent-attachments`.
  Tool names (`read_attachment`) and the wire are unaffected.

## [0.20.0] — 2026-07-22

### Added

- **Durable step persistence** — a model-backed, owner-scoped store for
  `pydantic-ai-harness`'s `StepPersistence` capability. Pass
  `AGUIServer(step_store=DefaultStepStore)` (the constructor *is* the
  `request -> StepStore` factory — the harness protocol carries no request, so
  the store binds one and is built per run) and every run records an append-only
  event log, a `(run_id, tool_call_id)` tool-effect ledger, and a continuable
  snapshot at each provider-valid boundary, keyed on the AG-UI `run_id`. Four new
  models under `django_ag_ui.contrib.store` (`StoredRun` / `StoredStepEvent` /
  `StoredSnapshot` / `StoredToolEffect`, migration `0003`) back
  `DefaultStepStore`, which structurally satisfies the harness `StepStore`
  protocol. Every row filters by the resolved owner, so a `run_id` from one user
  can't read another's runs; an anonymous request without `ALLOW_ANONYMOUS`
  degrades to no-op rather than aborting the run. Requires the `[harness]` extra.
  A custom backend is any `request -> StepStore` callable. See
  [Durable step persistence](https://artui.github.io/django-ag-ui/step-persistence/).
- **Resume / fork endpoints** — configuring a `step_store` also mounts owner-scoped
  `resume/<run_id>/` and `fork/<run_id>/` endpoints. Both seed a new run from a
  prior run's last continuable snapshot: the server loads it (a `run_id` from
  another owner is a clean `404`), injects it as the run's `message_history`
  (`AgentSession` gained the seam; `run_stream_native` composes it ahead of the
  client's new turn), and records the new run with `parent_run_id` pointing back
  at the source — so the parent is never mutated. `resume` and `fork` are two
  names for one mechanism (the harness's `continue_run` / `fork_run` are
  data-identical). The web-component checkpoint UI rides a downstream release.

## [0.19.0] — 2026-07-17

Configuration is now **per-endpoint**: collaborators are constructor arguments
taking real objects, and `DJANGO_AG_UI` is no longer read on the request path at
all. This makes running more than one AG-UI endpoint in one project actually
work — previously two mounts served, but only their tool registries could
differ. Everything else — toolsets, capabilities, the tool-guard policy, the
drf-mcp bridge, retry budgets, upload caps — was global.

**Breaking**, with a migration. Ten settings that named a class by dotted path
are removed (they raise if left in place, naming the replacement), `AppSettings`
/ `get_settings` and the `resolve_*` helpers are gone from the public API, and
settings now resolve when a server is built rather than per request. Every
remaining setting survives as a **default**, so a single-endpoint project that
configures settings and passes nothing keeps working.

The dotted paths only ever existed because `settings.py` cannot hold a live
object. `urls.py` can — which is also why `drf_mcp_server=internal_mcp` is
expressible at all: with one global path there was no way to say *which* agent
bridges to *which* MCP server. There is now no `import_string` anywhere in the
package.

See [Multiple endpoints](https://artui.github.io/django-ag-ui/configuration/#multiple-endpoints).

### Added

- **`AGUIConfig` + `build_ag_ui_config()`** — an endpoint's scalars, resolved
  **once** in `AGUIServer.__init__` and threaded to the agent view and every
  sub-view. Thirteen `get_settings()` calls across eight files re-read the
  settings on every request; read there they could only ever be global.

  ```python
  AGUIServer(registry, config=build_ag_ui_config(retries=5))
  ```

  Use `build_ag_ui_config(**overrides)` rather than constructing `AGUIConfig`
  directly — it layers your overrides over the project's settings instead of
  discarding them.

- **Collaborators as constructor arguments** on `AGUIServer` / `DjangoAGUIView`:
  `toolsets=`, `capabilities=`, `agent_factory=`, `drf_mcp_server=`,
  `service_specs=`, `provider=` (the stores already were). Passing objects lifts
  a constraint the dotted paths imposed — a collaborator needing constructor
  arguments could not be named by path, so `audit_logger=LoggingAuditLogger(...)`
  and `SimpleJWT`-style configured instances now just work.

- **`ScopedConversationStore`** — partitions a store between endpoints:

  ```python
  AGUIServer(registry, conversation_store=ScopedConversationStore(store, scope="internal"))
  ```

  Stores key threads by `(owner_id, thread_id)`, so two endpoints sharing one
  shared a user's thread list: a conversation started at `/internal/agent`
  appeared in `/public/agent`'s drawer and resumed there under the *public*
  agent's model, tools and guard policy. Prefixing the storage key avoids a
  migration and a `ConversationStore` protocol break (which would hit every
  custom store). Opt-in and explicit — wrapping automatically from the server's
  `namespace` would silently orphan an existing project's history.

  There is deliberately no `ScopedAttachmentStore`: attachments are
  id-referenced with no enumeration and already owner-scoped, so two endpoints
  sharing a store expose nothing across the user boundary. Thread *lists* are
  the case that leaks.

- `ModelConversationStore(allow_anonymous=)` / `ModelAttachmentStore(allow_anonymous=)`.
  `ALLOW_ANONYMOUS` turned out to be a **store** policy — only the model stores
  read it — so it lives there, with `DJANGO_AG_UI["ALLOW_ANONYMOUS"]` as the
  default. A subclass that overrides `__init__` and forgets `super()` fails
  **closed** (refusing anonymous requests) rather than defaulting open.

### Changed

- **`DJANGO_AG_UI` is no longer read on the request path.** Mutating settings no
  longer reconfigures an already-built server. If your tests wrap a request in
  `override_settings(DJANGO_AG_UI=...)` against a server built at URL-conf
  import, the change is now ignored — build the server inside the test with
  `config=build_ag_ui_config(...)` instead.

- `AgentFactoryFn` receives `AGUIConfig` instead of `AppSettings`:
  `(registry: ToolRegistry, config: AGUIConfig) -> Agent`.

- `build_tool_catalog(registry, *, drf_mcp_server=, service_specs=)`,
  `resolve_owner_id(request, *, allow_anonymous=)`, and the `ToolsView` /
  `ThreadsView` / `AttachmentsView` / `TranscribeView` constructors take the
  values they used to read from settings. Only affects code calling these
  directly.

- `provider=` no longer accepts a dotted-path string — pass the `Provider`.

- The `[drf-mcp]` extra now requires `djangorestframework-mcp-server>=0.12,<0.13`
  (was `>=0.9,<0.12`), picking up its per-server identity, session namespacing
  and RFC 8707 audience binding.

### Removed

- **Ten dotted-path settings**: `AGENT_FACTORY`, `TOOLSETS`, `CAPABILITIES`,
  `AUDIT_LOGGER`, `CONVERSATION_STORE`, `ATTACHMENT_STORE`,
  `TRANSCRIPTION_BACKEND`, `DRF_MCP_SERVER`, `SERVICE_SPECS`, `PROVIDER`. Each
  raises `ImproperlyConfigured` naming its replacement if left in settings —
  a silently-ignored `TOOLSETS` would mean an agent quietly losing its tools.

  ```python
  # before — settings.py
  DJANGO_AG_UI = {
      "TOOLSETS": ("myproject.toolsets.weather",),
      "CONVERSATION_STORE": "myproject.stores.MyStore",
  }

  # after — urls.py
  AGUIServer(registry, toolsets=[weather], conversation_store=MyStore())
  ```

- **`AppSettings` and `get_settings`** — a process-global settings snapshot is
  precisely what made two endpoints indistinguishable. `conf.py` keeps one
  primitive, `get_setting(name, default)`. Use `AGUIConfig` /
  `build_ag_ui_config` for an endpoint's resolved scalars.

- **`resolve_audit_logger`, `resolve_conversation_store`,
  `resolve_attachment_store`, `resolve_transcription_backend`,
  `resolve_agent_factory`, `resolve_dotted_instances`** — the whole dotted-path
  resolver layer, which existed only to turn strings back into objects.

## [0.18.1] — 2026-07-16

### Added

- Docs recipe: [Delegating to sub-agents](subagents.md) — wire the
  `pydantic-ai-harness` `SubAgents` capability through the existing
  `CAPABILITIES` seam (the `[harness]` extra) to give the agent a
  `delegate_task` tool over a roster of named child agents. Zero new package
  code — a stateless capability adopted like CodeMode; covered by an
  `importorskip`-guarded recipe test. Per-delegate limits (`usage_limits` /
  `timeout_seconds` / `max_calls` / `on_failure`) are fields on `SubAgent`.

## [0.18.0] — 2026-07-14

### Added

- **`[harness]` extra + a CodeMode batching recipe.** Optional
  `pip install django-ag-ui[harness]` pulls `pydantic-ai-harness` (and its
  `pydantic-monty` sandbox) — lazy-imported, so the core install stays `django` +
  `pydantic-ai-slim`. Its `CodeMode` capability drops into the existing
  `CAPABILITIES` seam to collapse many tools (notably a large drf-mcp bridge) into
  one sandboxed `run_code` tool the model batches in a single round-trip. New
  [CodeMode guide](code-mode.md).

### Changed

- **The drf-mcp bridge now carries each tool's `outputSchema` onto
  `ToolDefinition.return_schema`.** drf-mcp advertises an output schema by default
  (`INCLUDE_OUTPUT_SCHEMA`); the bridge previously dropped it. Propagating it means
  the tool's return type reaches the model — chiefly so CodeMode renders each
  bridged tool as a **typed** Python stub (`-> <Model>`) instead of `-> Any`. A
  service with no output serializer advertises no schema, so its stub stays
  untyped (unchanged). No effect on tool dispatch or results.

### Documentation

- **New "Tool approval (human-in-the-loop)" guide** documenting the end-to-end
  approval flow: enabling `TOOL_GUARD`, what counts as destructive, what the user
  sees (approve / deny / resume), how a custom (non-web-component) client drives
  the interrupt/resume loop, and the `ask_user` typed-question tool. Cross-linked
  from the `TOOL_GUARD` configuration section.

## [0.17.0] — 2026-07-14

### Added

- **Server-side tool-approval interrupt/resume loop (HITL, part 1 — "turn it on").**
  A tool flagged `requires_approval` now finishes the run on a `RUN_FINISHED`
  *interrupt* outcome (carrying the tool call id and an approve/deny/edit response
  schema) instead of executing; a follow-up run carrying `RunAgentInput.resume[]`
  approves (runs the tool), denies, or overrides its arguments. The entire
  lifecycle is upstream (pydantic-ai + the AG-UI adapter) and was already driven by
  `AgentSession` — this release unlocks it:
  - Pins a direct `ag-ui-protocol>=0.1.19,<0.2` dependency (the interrupt/resume
    protocol floor; `pydantic-ai-slim` only floors it at `>=0.1.10`).
  - Puts `DeferredToolRequests` in the agent `output_type`, so approval works for
    **server-side** tools too — the AG-UI adapter only augments `output_type` when a
    run carries *frontend* tools, so a server-only gated tool would otherwise crash
    the run with a `RUN_ERROR`.

  This part turns the loop *on*; the `TOOL_GUARD` policy below is what flags tools.

- **`ToolGuard` — opt-in server-side approval gate (HITL, part 2 — the policy).**
  A new `DJANGO_AG_UI["TOOL_GUARD"]` setting composes a `ToolGuard` capability
  that flips **destructive** server-side tools to require approval (`kind=
  "unapproved"`) at `prepare_tools` time, so they defer to the interrupt loop
  above instead of running mid-stream. Off by default — no surprise gates.
  - Destructiveness is unified from three sources: a registry
    `@tool(destructive=True)`; a drf-mcp tool whose MCP `readOnlyHint` is `False`
    (the bridge now reads the tool `annotations` it previously discarded and
    stamps a `DESTRUCTIVE_METADATA_KEY` onto the tool definition — **no drf-mcp
    release needed**); and per-name `REQUIRE_APPROVAL` / `EXEMPT` overrides
    (`EXEMPT` wins).
  - Only `function` tools are flipped — an `external` (frontend) tool is already
    gated client-side, an `output` tool isn't executed.
  - See [`TOOL_GUARD`](configuration.md#tool_guard) for the settings shape.

### Changed

- **`AuditCapability` now declares its composition order** (`get_ordering()` →
  outermost) instead of relying on list position at the `build_agent` call site.
  This makes capability composition deterministic now that a second capability
  (`ToolGuard`) can join the chain: pydantic-ai's `CombinedCapability`
  topologically sorts by these constraints, so audit stays outermost (wrapping
  every tool execution) regardless of insertion order. No behavioural change with
  a single capability.

## [0.16.0] — 2026-07-13

### Changed

- **`SERVICE_SPECS` now uses `SpecCapability` instead of a bare `SpecToolset`.**
  The exposed tool set is byte-identical, but the spec path
  is now a Pydantic-AI *capability* on `AgentConfig.capabilities`, so it also
  teaches the model `SpecToolset`'s conventions — that list tools accept
  `page` / `limit` / `order`, and the error contract (an `{"error": …}` result is
  a final answer, a retry message means fix the argument, a permission error is
  final) — via instructions appended to the system prompt, closing the gap where
  the model rediscovered them by failing a call. Requires
  `djangorestframework-pydantic-ai>=0.5` (the `[spec-tools]` extra pin moves from
  `>=0.2,<0.4` to `>=0.5,<0.6`). Name-collision precedence, the tool-card catalog,
  and the per-request user binding are unchanged. The internal
  `django_ag_ui.integrations.build_spec_toolset` helper is replaced by
  `build_spec_capability` (not a public export).

## [0.15.0] — 2026-07-10

### Added

- **`AuditCapability`.** The audit boundary re-modelled as a Pydantic-AI
  capability on the `wrap_tool_execute` lifecycle hook, so **every** tool the
  agent runs is audited — registry tools and composed toolsets (drf-mcp / spec /
  attachment) alike, where the old per-tool wrapper saw only registry tools.
  `AuditEvent` gains optional context fields: `ip_address` (filled by the view
  from the driving request via the new `AgentConfig.audit_ip_address`), and
  `organization_id` / `target_type` / `target_id` for custom sinks;
  `LoggingAuditLogger` appends them to the log line when set. Recording is
  **non-raising** — a sink that throws is caught and logged to the
  `django_ag_ui.audit` Python logger, so a broken audit backend degrades to
  lost audit records instead of a broken agent run.
- **`AgentSession`** — one run's orchestration (adapter, stream composition,
  persistence, cancel handling) extracted from `DjangoAGUIView` into a public
  class, so the pipeline is drivable as a plain async iterator (testable apart
  from SSE, reusable under another transport). The view keeps its exact
  behaviour and public API.
- **`MANAGE_SYSTEM_PROMPT` setting** (`"server"` default): who owns the system
  prompt on the AG-UI wire. `"server"` strips a client-posted system message
  before it reaches the model; `"client"` honours it.
- **`ALLOW_UPLOADED_FILES` setting** (`False` default): whether `UploadedFile`
  references in client-submitted messages are honoured — they are fetched with
  the server's credentials, so they stay off unless the client is trusted. The
  attachment flow is unaffected (it travels server-issued refs in message text,
  not AG-UI file parts).

### Changed (breaking)

- **The `pydantic-ai-slim` floor moves to `>=2,<3`** (core and the
  `anthropic` / `openai` / `google` extras): the capability seam
  `AuditCapability` is built on (`pydantic_ai.capabilities`) and the AG-UI
  adapter's server-trust knobs are v2-only. The 1.x line is no longer supported.

### Verified

- Pydantic-AI's `sanitize_messages` hardening runs on the view's hand-composed
  streaming path (client-posted system prompts are stripped by default), the
  reasoning filter's `REASONING_*` event naming holds on the locked 2.x, and
  the attachment flow is unaffected by the `allow_uploaded_files` default —
  each now pinned by session-level tests.

## [0.14.0] — 2026-07-10

### Added

- `DRFMCPToolset(max_retries=...)` — each tool's retry budget: how many times a
  `ModelRetry` (malformed arguments, a service-raised validation error) is fed
  back to the model before the run aborts. Defaults to `1`, matching
  pydantic-ai's own function-tool default.

### Changed (breaking)

- **`DrfMcpToolset` is renamed `DRFMCPToolset`**, matching the capitalized
  acronyms of its sibling classes (`MCPServer`, `AGUIServer`) and PEP 8's
  CapWords convention. The class is built internally by the view from the
  `DRF_MCP_SERVER` setting, so only code importing it directly from
  `django_ag_ui.integrations.drf_mcp` needs the one-line rename; no alias is
  kept.

### Changed

- `DRFMCPToolset` now subclasses `pydantic_ai.toolsets.AbstractToolset`
  directly (the documented extension point) instead of `ExternalToolset`,
  building its tool definitions `kind="function"` from the start. Previously
  it inherited from a base class that models the opposite of in-process
  execution (external tools are *deferred* to the client) and re-stamped every
  tool definition back to `kind="function"` per run — the version-fragile seam
  behind the historically tight `<2` pydantic-ai pin. Public API and tool
  behaviour are otherwise unchanged.

### Fixed

- A bridged tool's `ModelRetry` (malformed arguments, a service-raised
  validation error) now actually reaches the model to self-correct, as
  documented. `ExternalToolset` pinned every tool's retry budget to `0`, so in
  a real agent run the first `ModelRetry` aborted the run with
  `UnexpectedModelBehavior` instead of retrying. Pinned by a full agent-run
  integration test.

## [0.13.0] — 2026-07-09

### Removed

- Remove the inert server-side confirmation machinery: the `needs_confirmation`
  helper (and its `django_ag_ui.policy.auto_confirm` module) and the
  `AUTO_CONFIRM` setting / `AppSettings.auto_confirm` field. These never gated
  anything — server-side tools execute mid-stream, so `@tool(destructive=True)`
  only ever reached the LLM as an `x-destructive` schema hint, never a runtime
  gate. Per-tool `destructive=` / `confirm=` metadata and the `x-destructive` /
  `x-confirm` schema stamps are unchanged (they remain LLM/client hints, and the
  web component still gates *client-registered* tools). A real server-side gate is
  planned separately (a `ToolGuard` + typed `ask_user` mechanism).
  **Breaking:** the `needs_confirmation` export and the `AUTO_CONFIRM` setting are
  gone; a project that set `AUTO_CONFIRM` should drop it (it was a no-op).

## [0.12.1] — 2026-07-08

### Changed

- Widen the `pydantic-ai-slim` dependency constraint from `>=1.0,<2` to
  `>=1.0,<3` (core plus the `anthropic` / `openai` / `google` provider extras),
  so the package installs against Pydantic-AI 2.x. Verified against
  `pydantic-ai-slim` 2.6.0. The 1.x line remains supported.
- Widen the `[spec-tools]` extra's `djangorestframework-pydantic-ai` pin to
  `>=0.2,<0.4` (was `<0.3` — stale; the backing package is at 0.3.x) and the
  `[drf-mcp]` extra's `djangorestframework-mcp-server` pin to `>=0.9,<0.12`
  (was `<0.11`). Together these let a project resolve `pydantic-ai-slim` 2.x
  through the optional bridges without back-tracking to the 1.x line.

### Notes on Pydantic-AI 2.x

`build_model` delegates provider-prefix → model-class resolution to Pydantic-AI
(there is no hand-maintained table), so it inherits these 2.x vocabulary
changes for projects that install `pydantic-ai-slim>=2`:

- The bare `openai:` prefix now builds an `OpenAIResponsesModel` (the Responses
  API) rather than an `OpenAIChatModel`. Use `openai-chat:` for the Chat
  Completions model.
- Bare model names no longer infer a provider — `claude-sonnet-4-5` (no
  `provider:` prefix) previously resolved to Anthropic; it now raises
  `ImproperlyConfigured` pointing at the `PROVIDER` setting. Pass an explicit
  `provider:name` string.
- The `google-gla:` and `google-vertex:` provider prefixes were removed
  upstream; only `google:` remains (our `gemini:` → `google:` alias is
  unaffected).

## [0.12.0] — 2026-07-08

### Added

- **`AGUIServer` — one config object with a namespaced `.urls`.** The
  Django-idiomatic front door for the package: construct it once with the tool
  registry (plus optional stores / skills / auth) and mount its `.urls` the
  `django.contrib.admin` `site.urls` way — `path("agent/", server.urls)`. It
  builds the agent view **and** every sub-view (tools / skills / threads /
  attachments / transcribe) internally from the registry passed **once** (no
  `tools=registry` echo), forwards one `require_authenticated` / `get_user` /
  `authorize` policy to all of them, and mounts each persistence sub-view only
  when its backend is active (a non-`Null` store, resolved from `DJANGO_AG_UI` by
  default or passed explicitly). `.urls` returns the
  `(patterns, app_name, namespace)` triple `path()` mounts directly — the
  `admin.site.urls` idiom, `path("agent/", server.urls)` with no `include()` — so
  endpoints are **namespaced** and reversible — `reverse("ag_ui:endpoint")`,
  `"ag_ui:tools"`, `"ag_ui:threads"`, … — and two mounts no longer collide on flat
  global names. Override the namespace with `namespace=`.

### Removed (breaking)

- **`get_urls` is removed** in favour of `AGUIServer`. It was a free factory that
  returned a bare, un-namespaced pattern list and required pre-building the view
  then re-passing the same registry as `tools=`. Migrate:

  ```python
  # before
  from django_ag_ui import DjangoAGUIView, get_urls

  urlpatterns = [
      *get_urls(DjangoAGUIView(registry), prefix="agent/", tools=registry, threads=store),
  ]

  # after
  from django_ag_ui import AGUIServer

  urlpatterns = [
      path("agent/", AGUIServer(registry, conversation_store=store).urls),
  ]
  ```

  The endpoint URL **names are now namespaced** — update `reverse()` /
  `{% url %}` calls from the old flat names (`django_ag_ui`, `django_ag_ui_tools`,
  `django_ag_ui_threads`, …) to `"<namespace>:endpoint"`, `"<namespace>:tools"`,
  `"<namespace>:threads"`, … (default namespace `"ag_ui"`). The threads /
  attachments / transcribe sub-views now mount automatically when their store is
  configured in settings, so passing them explicitly is only needed to override
  the settings-resolved backend.

## [0.11.1] — 2026-07-03

### Changed

- Adopted the current sibling-package release lines. The `[spec-tools]` extra now
  requires `djangorestframework-pydantic-ai>=0.2,<0.3` — 0.2.0 renamed its import
  to `rest_framework_pydantic_ai`, and `build_spec_toolset` was updated to import
  the new name. The `[drf-mcp]` extra's `djangorestframework-mcp-server` pin was
  widened to `>=0.9,<0.11` to allow the published 0.10.x line.

## [0.11.0] — 2026-07-02

### Added

- **Thread-index cap + `?limit`.** `GET threads/` returns at most
  `DJANGO_AG_UI["THREAD_LIST_LIMIT"]` rows (default 200); the client may request
  fewer via `?limit=N` and a larger value is clamped to the ceiling, so a user
  with thousands of threads no longer fetches and serializes all of them per
  drawer open. `ConversationStore.list` gains a `limit` argument.
- **`ConversationStore.exists()`.** A cheap owner-scoped presence check
  (no message body loaded). The rename endpoint now probes it instead of loading
  and deserializing the whole thread just to 404. Model-backed stores answer with
  a metadata-only `.exists()` query.

### Changed (breaking)

- **`OpenedAttachment.content` is now an open readable stream, not `bytes`.**
  Downloads stream the file via `FileResponse` instead of buffering it
  whole in memory, so a large attachment (with the size cap disabled) no longer
  lands in memory. `AttachmentStore.open` returns the open handle; the download
  view and the `read_attachment` tool consume/close it. A custom
  `AttachmentStore` that built `OpenedAttachment(content=<bytes>)` must now pass a
  readable binary handle.
- **`ConversationStore` gains required `exists()` and a `limit` on `list()`.** A
  custom store implementation must add `exists()` and accept `limit=` on `list()`.

### Fixed

- **Rename / upload title & filename caps.** A `PATCH threads/<id>/`
  title longer than the model's `CharField(max_length=255)` is truncated rather
  than raising a database `DataError` on a strict backend. (Uploaded filenames
  were already truncated to 255 by Django's `UploadedFile`.)
- **Cross-toolset name-collision guard.** The drf-mcp, `SpecToolset`, and
  `read_attachment` toolset builders previously each excluded only the `@tool`
  registry's names, so if `DRF_MCP_SERVER` and `SERVICE_SPECS` exposed the same
  tool name (or either exposed `read_attachment`), pydantic-ai raised a duplicate
  `UserError` mid-run while the catalog looked clean. One `seen` set is now
  threaded through all three builders in `build_tool_catalog`'s precedence order
  (registry → drf-mcp → spec → attachment) so a duplicate can't reach the run.
- **Early upload abort.** A `CappedUploadHandler` aborts an oversized
  upload mid-parse (honoring `ATTACHMENT_MAX_BYTES`) instead of spooling the whole
  body to a temp file before the 413.
- **Transcription client reuse + timeout.** `OpenAITranscriptionBackend`
  caches its `AsyncOpenAI` client on the instance rather than constructing one
  (with a new connection pool) per call, and sets a bounded default `timeout`
  (60 s, overridable) instead of the SDK's 10-minute default.

## [0.10.0] — 2026-07-02

### Added

- **`authorize=` predicate on every view + `get_urls`.** All the mounted views
  (`DjangoAGUIView`, `ToolsView`, `SkillsView`, `ThreadsView`, `AttachmentsView`,
  `TranscribeView`) and `get_urls` now accept an optional
  `authorize(request) -> bool` predicate, run *after* the acting user is
  established. A failing predicate denies with **403** (authenticated but
  forbidden) — as distinct from `require_authenticated`'s **401** — returning
  JSON, not an HTML login redirect. This is the seam a staff-gated mount uses
  (`authorize=lambda r: r.user.is_staff`).
- **`get_urls` forwards the auth seam to every sub-view it builds.**
  `require_authenticated` / `get_user` / `authorize` passed to `get_urls` now
  reach the skills, tools, threads, attachments, and transcribe endpoints, so a
  single call locks the whole mount down (the agent `view` carries its own auth,
  set when you construct `DjangoAGUIView`). Defaults stay open.
- **`DJANGO_AG_UI["ALLOW_ANONYMOUS"]` setting** (default `False`) governing how
  the model-backed stores treat anonymous requests — see below.

### Security

- **Model-backed stores no longer collapse every anonymous visitor into one
  shared owner bucket.** Previously an anonymous request resolved to owner id
  `None` → stored as `""`, so *all* anonymous visitors shared one bucket and
  could list / load / rename / delete / download each other's threads and
  attachments. The stores now resolve the owner via `resolve_owner_id`: an
  authenticated user's pk, or — only when `ALLOW_ANONYMOUS=True` — a per-browser
  `anon:<session_key>` bucket. With `ALLOW_ANONYMOUS` off (the default) an
  anonymous store operation raises `AnonymousOperationError`, which the
  persistence views turn into **403** and the agent endpoint's save path skips
  (the run still streams; it just isn't persisted). Authenticate the endpoints
  (`require_authenticated=True` / `get_user`) whenever a store persists.

### Fixed

- `get_urls`' docstring now documents the `threads/<id>/` **PATCH rename** route
  and the anonymous-scoping caveat.

## [0.9.0] — 2026-06-30

### Added

- **drf-services specs as tools, no MCP hop.** A new `SERVICE_SPECS`
  setting (dotted path to a `name -> ServiceSpec/SelectorSpec` mapping) exposes
  drf-services specs to the agent via `djangorestframework-pydantic-ai`'s
  `SpecToolset` — dispatched in-process through drf-services' transport-neutral
  surface, **without** standing up an MCP server. It drops into the same
  per-request `AgentConfig.toolsets` seam as the drf-mcp bridge: the agent acts
  as the logged-in AG-UI user, each spec's `permission_classes` are enforced, a
  registry `@tool` wins a name collision, and the spec tools' labels surface in
  the `data-tools-url` catalog. Requires the new `[spec-tools]` extra
  (`djangorestframework-pydantic-ai`), imported lazily.

## [0.8.0] — 2026-06-30

### Added

- **Voice input (server).** A new `TranscriptionBackend` Protocol (async,
  owner-scoped `transcribe`) with a `NullTranscriptionBackend` default (voice
  off → `410`), resolved from `DJANGO_AG_UI["TRANSCRIPTION_BACKEND"]` via
  `resolve_transcription_backend`. `get_urls(view, transcribe=backend)` mounts a
  `TranscribeView` at `<prefix>transcribe/` (POST a multipart `audio` clip →
  `{"text": "<transcript>"}`), server-validated by `TRANSCRIPTION_MAX_BYTES` /
  `TRANSCRIPTION_ALLOWED_TYPES` and carrying the same `require_authenticated` /
  `get_user` auth seam as the agent endpoint. The opt-in
  `django_ag_ui.contrib.transcription.openai_transcription_backend.OpenAITranscriptionBackend`
  is a ready reference impl over any OpenAI-compatible `/audio/transcriptions`
  endpoint (lazy `openai` import via the `[openai]` extra; subclass to change the
  model or `base_url`). New exports: `TranscriptionBackend`,
  `NullTranscriptionBackend`, `TranscribeView`, `resolve_transcription_backend`.
- **Model reasoning forwarding.** When a reasoning model is configured to think
  (via `MODEL_SETTINGS`), its chain-of-thought now streams to the client as the
  standard AG-UI reasoning events Pydantic-AI emits — a pure pass-through (no
  protocol extension), and the run transcript ignores the ephemeral events so
  nothing reasoning-related is persisted. The new `FORWARD_REASONING` setting
  (default `True`) gates it: set `False` to let the model reason privately while
  the events are stripped from the stream.

## [0.7.0] — 2026-06-25

### Added

- **File uploads (server side).** A new `AttachmentStore` Protocol
  (async, owner-scoped `save` / `open` / `delete`) is the persistence seam for
  files a user attaches to a conversation, set via
  `DJANGO_AG_UI["ATTACHMENT_STORE"]`. The package ships `NullAttachmentStore`
  (the default — uploads disabled, the endpoint answers `410`) and an abstract
  `ModelAttachmentStore` base (async wrapping + owner scoping over three sync
  ops). Uploads return a lightweight `AttachmentRef` (`id`/`name`/`mime`/`size`),
  never bytes — the AG-UI message stream stays vanilla.
- **`AttachmentsView`**, mounted by `get_urls(view, attachments=<store>)` at
  `<prefix>attachments/` (POST multipart upload → `201` ref) and
  `<prefix>attachments/<id>/` (GET download, DELETE). Uploads are validated
  **server-side** against `ATTACHMENT_MAX_BYTES` (oversize → `413`) and
  `ATTACHMENT_ALLOWED_TYPES` (disallowed → `415`); downloads stream as an
  `attachment` with `X-Content-Type-Options: nosniff`. Every operation is
  owner-scoped — another user's id reads as `404` — with the same
  `require_authenticated` / `get_user` auth seam as `DjangoAGUIView`.
- **`read_attachment` tool.** When an attachment store is configured, the view
  wires a per-request `read_attachment(attachment_id)` tool onto the agent,
  scoped to the acting user, so the model reads a file's contents server-side
  (text inlined; binary summarised) — the bytes never ride the wire. A consumer
  that registers its own `read_attachment` keeps it (registry tools win).
- **New settings:** `ATTACHMENT_STORE` (dotted path, default `None` = off),
  `ATTACHMENT_MAX_BYTES` (default 10 MiB, `0` disables), and
  `ATTACHMENT_ALLOWED_TYPES` (default `()` = any).
- **Reference durable file store (opt-in).** The `django_ag_ui.contrib.store`
  app now also ships a `StoredAttachment` model + migration and
  `DefaultAttachmentStore` (a `ModelAttachmentStore` subclass keeping bytes in
  Django `Storage` — S3/GCS via `STORAGES` — and metadata in a row, owner-scoped
  by an opaque `attachment_id`). The base package still ships no model.

## [0.6.0] — 2026-06-24

### Added

- **Thread index for the chat-history drawer (server side).**
  `ConversationStore` gains an async `list(*, request)` returning owner-scoped
  `ConversationMeta` (`thread_id`, `title`, `updated_at`, `preview`) — **metadata
  only**, no message bodies — so a thread list stays cheap. `NullConversationStore`
  lists nothing; `DjangoSessionConversationStore` enumerates the session's own
  threads (titles/previews derived from messages, `updated_at` stamped on save);
  `ModelConversationStore` adds a `_list(owner_id)` hook that **defaults to `[]`**
  (listing is opt-in, so existing subclasses keep working) and is overridden for
  a cheap column-backed listing.
- **`ThreadsView`**, mounted by `get_urls(view, threads=<store>)` at
  `<prefix>threads/` (GET — the user's threads) and `<prefix>threads/<id>/`
  (GET messages, **PATCH rename**, DELETE). Every operation is owner-scoped —
  another user's thread reads as `404` — and the view carries the same
  `require_authenticated` / `get_user` auth seam as `DjangoAGUIView`.
- **Thread rename.** `ConversationStore` gains `rename(thread_id, title, *, request)`.
  `DjangoSessionConversationStore` persists the title (it overrides the derived
  one in `list`); `ModelConversationStore` adds a `_rename(thread_id, title,
  owner_id)` hook that **defaults to a no-op** (override with a `title` column);
  `NullConversationStore` is a no-op. `PATCH <prefix>threads/<id>/` takes
  `{"title": "..."}` — a blank title is `400`, a missing/cross-owner thread `404`.
- **Reference durable store (opt-in).** A new `django_ag_ui.contrib.store` app
  ships a `StoredConversation` model + migration and `DefaultConversationStore`
  (a `ModelConversationStore` subclass implementing fetch/store/remove/list/rename
  with denormalised `title`/`preview`/`updated_at` columns for a cheap thread
  list). Enable it by adding `"django_ag_ui.contrib.store"` to `INSTALLED_APPS`,
  running `migrate`, and pointing `DJANGO_AG_UI["CONVERSATION_STORE"]` at it.
  The base package still ships no model, so projects that don't opt in get no
  migration.

## [0.5.0] — 2026-06-23

### Changed

- **The drf-mcp bridge now rides drf-mcp's public in-process surface** instead of
  importing handler internals. `DrfMcpToolset` lists tools via
  `MCPServer.list_tools` and executes them via `MCPServer.acall_tool` (drf-mcp's
  transport-complete in-process methods), passing the Django `request` +
  `request.user` so the call context is built inside drf-mcp. Behaviour is
  unchanged — the same merged `inputSchema`, serializer validation, permissions,
  and error mapping as before — but the bridge no longer reaches into
  `handle_tools_list` / `handle_tools_call_async` / `MCPCallContext`. **Requires
  `djangorestframework-mcp-server >= 0.9`** (the pin is now `>=0.9,<0.10`).

## [0.4.0] — 2026-06-12

### Added

- **Cancelling a run is now handled explicitly** (AG-UI has no server-side
  cancel route — the client aborts the streaming request and the server
  observes the disconnect). The view's event stream is wrapped in a
  teardown-aware guard that, on `CancelledError`/`GeneratorExit`:
    - **guarantees provider teardown** — the innermost event generator (whose
      context manager owns the model provider's streaming request) is closed
      explicitly rather than left to garbage-collection order, so no orphaned
      upstream generation keeps billing after the client stopped listening;
    - **persists the partial exchange** — with a non-null
      `CONVERSATION_STORE`, the truncated conversation (client history plus
      the assistant text and completed tool calls streamed so far, dropping
      partially streamed tool calls) is saved with the same thread/owner
      scoping as a completed run;
    - **audits the cancellation** — the configured `AuditLogger` receives a
      run-level `AuditEvent` with `tool_name="agent.run"`, `success=False`,
      and an `error` starting with `"cancelled:"`, riding the existing
      `record()` surface so custom loggers keep working unchanged;
    - **re-raises the cancellation** — persist/audit failures are logged,
      never substituted for the `CancelledError`.

  No new settings and no new endpoint: cancellation stays transport-level,
  and partial persistence follows the store you already configured.

## [0.3.1] — 2026-06-10

### Fixed

- **The `get_user` auth hook now accepts sync or async callables** and runs
  sync hooks off the event loop (`sync_to_async`, thread-sensitive), so the
  headline use case — a sync ORM token → user lookup — works without
  `SynchronousOnlyOperation`. Async hooks, previously called without being
  awaited (a coroutine landed on `request.user` and the auth gate silently
  failed), now work too. A sync hook that returns a coroutine (e.g. a
  `functools.partial` over an async fn) is awaited rather than leaked.
- **`require_authenticated` no longer crashes under ASGI with DB-backed
  sessions**. The lazy `request.user` is materialized in a worker
  thread before the gate, instead of being resolved on the event loop; the
  cached resolution also makes later loop-side readers (the drf-mcp
  bridge's `TokenInfo`, conversation ownership) safe.
- **Bridge errors no longer kill the chat**. The drf-mcp bridge
  previously raised `RuntimeError` for every `JsonRpcError`, which
  pydantic-ai treats as fatal — the most common failure (the model sending
  slightly wrong arguments) emitted `RUN_ERROR` and ended the run. Now:
  malformed-arguments (`-32602`) and service-raised validation raise
  `pydantic_ai.ModelRetry` carrying the field errors so the model
  self-corrects; business-rule failures and missing rows (drf-mcp 0.7's
  `isError` results) are returned as model-readable `{"error": {...}}`
  content; a hard `RuntimeError` is reserved for genuine protocol faults
  (unknown tool, auth, rate limits).
- **Tool-name collisions no longer break the agent**. The catalog
  deduped registry-vs-drf-mcp collisions ("registry wins") but the agent
  registered both, so pydantic-ai raised `UserError` at the first run. The
  drf-mcp toolset now receives the registry's names and skips collisions —
  catalog and agent agree on one rule.
- **The bridge no longer pins a hardcoded MCP protocol version**.
  Synthesised in-process calls advertise drf-mcp's own first supported
  version (`REST_FRAMEWORK_MCP["PROTOCOL_VERSIONS"][0]`), so the bridge
  tracks the server across upgrades.

### Added

- **Auth seam on the catalog views**. `ToolsView` and `SkillsView`
  accept the same `require_authenticated` / `get_user` (sync or async) pair
  as `DjangoAGUIView`, so one policy covers the agent endpoint and the
  catalogs it advertises — previously both answered any anonymous GET, even
  with a locked-down agent endpoint. Defaults stay open for backwards
  compatibility; lock the catalogs down whenever the endpoint is.
- Shared authorize helpers in `django_ag_ui.utils` (`aauthorize` /
  `authorize` / `acall_get_user` / `call_get_user`) — the single policy
  implementation behind all three views.

### Changed

- **Dependency ranges tightened**: `pydantic-ai-slim[ag-ui]` is now
  capped `>=1.0,<2` (the bridge touches semi-internal pydantic-ai surface —
  `ExternalToolset.tool_defs`, tool-def re-stamping), and the `drf-mcp`
  extra now requires `djangorestframework-mcp-server>=0.7,<0.8` — the range
  actually tested, and the floor that returns business failures as
  `isError` results (which the bridge's error mapping consumes).
- **CSRF guidance made prominent**: the view keeps `csrf_exempt=True` by
  default (right for header-token auth), but cookie-authenticated
  deployments should pass `csrf_exempt=False` — tools act as
  `request.user`, so an unprotected cookie-auth endpoint lets a third-party
  page drive the agent as the logged-in user. Documented in the quickstart
  and the view docstring.

## [0.3.0] — 2026-06-03

### Added
- **Tool-metadata catalog.** A read-only `ToolsView` (GET, JSON) returns the
  agent's server-tool catalog; `get_urls(view, tools=registry)` mounts it at
  `<prefix>tools/` (named `django_ag_ui_tools`), passing the same `ToolRegistry`
  the view uses. `build_tool_catalog(registry)` builds the list — each entry is
  `{"name", "summary", "description"?}`. `summary` is always present, resolved
  from a fallback chain: registry `@tool(summary=…)` → a prettified tool name
  (`query_model` → "Query model"); for drf-mcp tools `display_name` → `title` →
  prettified name. `description` is included when available (`ToolSpec.description`,
  or drf-mcp `display_description` → `description`); registry tools win on name
  collisions. **Purpose:** server-side tools execute server-side, so their JSON
  Schema never reaches the browser — the catalog is the channel the web component
  fetches via its `data-tools-url` attribute to label tool-call cards.

### Changed
- The `[drf-mcp]` extra now requires `djangorestframework-mcp-server>=0.6.1`
  (which pulls `djangorestframework-services>=0.15.0`). Additive, no code change:
  it lets the tool catalog read drf-mcp tools' `display_name` / `display_description`
  binding metadata (consumer-only, never on the MCP wire) as the label source.

## [0.2.2] — 2026-06-02

### Fixed
- **drf-mcp tools are now actually executed in-process.** `DrfMcpToolset`
  extended `ExternalToolset`, whose tools are `kind="external"` — Pydantic-AI
  *defers* those: it yields the call to the client and ends the run, never
  invoking the toolset's `call_tool`. So drf-mcp tool calls were handed off and
  silently dropped (no `TOOL_CALL_RESULT`, the model never continued, and an
  AG-UI client's pending indicator would hang). The toolset now advertises its
  tools as `kind="function"`, so the run loop runs them via the per-user
  `MCPCallContext` and streams a real `TOOL_CALL_RESULT`. Regression test drives
  a full agent run, not just a direct `call_tool`.

## [0.2.1] — 2026-06-02

### Fixed
- `API_KEY`-based model construction now works for **every provider Pydantic-AI
  knows** (`openai-responses`, `groq`, `bedrock`, …), not just a hand-maintained
  short list. `build_model` delegates the `provider:name` → Model-class mapping
  to Pydantic-AI's own `infer_model`, injecting the key via a `provider_factory`,
  so `MODEL = "openai-responses:…"` with an `API_KEY` no longer raises. A bare
  model name Pydantic-AI can map to a provider (e.g. `claude-…`) is accepted too.
- The **drf-mcp toolset** now sources each tool's schema from drf-mcp's own
  `tools/list` instead of re-deriving it from the input serializer alone. So the
  agent sees the full advertised `inputSchema` — a selector tool's
  filter / ordering / pagination arguments and the `additionalProperties` policy,
  not just the serializer's fields — matching the HTTP transport exactly.

### Changed
- `DEFAULT_SYSTEM_PROMPT` gained gentle steering for two common failure modes:
  use a listing/search tool's arguments to find things by name and then act on
  the result (don't stop at the lookup), treat "open / go to / show me" as
  navigation, and always finish a turn with a reply or completed action.

## [0.2.0] — 2026-06-02

### Added
- `@tool(confirm="…")` / `ToolSpec.confirm` — an optional human-readable
  confirmation prompt for a destructive tool, stamped into the JSON Schema as
  the `x-confirm` extension (`X_CONFIRM_KEY`) for the frontend to display.
- `DJANGO_AG_UI["API_KEY"]` and `["PROVIDER"]` — supply the model's API key (or
  a full `Provider` instance / dotted path) explicitly instead of inferring it
  from the environment, while keeping the built-in toolset wiring. `MODEL` may
  also be a pre-built `Model` instance.
- Provider extras `django-ag-ui[anthropic]`, `[openai]`, `[google]`.
- **Skills** — `SkillRegistry` + `SkillSpec` (pre-defined prompts) and a
  read-only catalog endpoint mounted by `get_urls(view, skills=registry)` at
  `<prefix>skills/`, serving the JSON the web component consumes.
- `DjangoAGUIView(require_authenticated=True)` fails closed (401) for
  unauthenticated requests, and a `get_user(request)` hook establishes the user
  (assigned to `request.user`) before tools run — closing the "tools run as
  AnonymousUser" footgun. The contract is documented on the view.
- `@tool(summary="…")` / `ToolSpec.summary` → `x-summary` (`X_SUMMARY_KEY`): a
  short display label the frontend shows on the tool-call card.

### Changed
- `DEFAULT_SYSTEM_PROMPT` now steers the model to call destructive tools
  directly and rely on the client's explicit confirmation step, instead of
  asking the user to confirm in prose.
- **Dependency: `pydantic-ai[ag-ui]` → `pydantic-ai-slim[ag-ui]`.** Drops the
  full meta-package's logfire / fastmcp / temporalio / otel footprint. **Action
  required:** install a provider — `pip install django-ag-ui[anthropic]` (or
  `[openai]` / `[google]`, or the provider lib directly) — to use a
  `"provider:model"` `MODEL` string.

### Notes
- The AG-UI endpoint now emits a one-time `RuntimeWarning` when served over WSGI
  (SSE can't stream there); deploy under ASGI (Daphne / Uvicorn).

## [0.1.1] — 2026-06-01

### Fixed
- `build_input_schema` derives parameter types from raw annotations
  (`inspect.signature(eval_str=True)`) instead of `typing.get_type_hints`, so
  the JSON Schema is identical across Python versions — Python ≤ 3.10 no longer
  adds a spurious `nullable: true` to `None`-defaulted parameters.

### Changed
- Expanded README (full badge set + quickstart); the release now publishes a
  coverage badge to `gh-pages` for the README's coverage shield.

## [0.1.0] — 2026-06-01

### Added
- `ToolRegistry` + the `@tool` decorator (`destructive=` / `category=`), with
  JSON-Schema derived from signatures and `x-destructive` / `x-category`
  extensions.
- `DjangoAGUIView`, an async endpoint over Pydantic-AI's `AGUIAdapter` (SSE),
  plus `get_urls()` for mounting.
- `AgentConfig` + `build_agent`, and the `DJANGO_AG_UI` settings (`MODEL`,
  `MODEL_SETTINGS`, `RETRIES`, `AGENT_FACTORY`, `TOOLSETS`, `CAPABILITIES`,
  `AUTO_CONFIRM`, `SYSTEM_PROMPT`).
- `AuditLogger` protocol with `NullAuditLogger` / `LoggingAuditLogger`.
- Opt-in server-side conversation persistence: the `ConversationStore` protocol,
  `NullConversationStore` (default, stateless), `DjangoSessionConversationStore`,
  and the abstract `ModelConversationStore` base.
- In-process `drf-mcp` toolset bridge behind the `[drf-mcp]` extra.

[Unreleased]: https://github.com/Artui/django-ag-ui/compare/v0.152.0...HEAD
[0.152.0]: https://github.com/Artui/django-ag-ui/compare/v0.151.0...v0.152.0
[0.151.0]: https://github.com/Artui/django-ag-ui/compare/v0.150.0...v0.151.0
[0.150.0]: https://github.com/Artui/django-ag-ui/compare/v0.149.0...v0.150.0
[0.149.0]: https://github.com/Artui/django-ag-ui/compare/v0.148.0...v0.149.0
[0.148.0]: https://github.com/Artui/django-ag-ui/compare/v0.147.0...v0.148.0
[0.147.0]: https://github.com/Artui/django-ag-ui/compare/v0.146.0...v0.147.0
[0.146.0]: https://github.com/Artui/django-ag-ui/compare/v0.145.0...v0.146.0
[0.145.0]: https://github.com/Artui/django-ag-ui/compare/v0.144.0...v0.145.0
[0.144.0]: https://github.com/Artui/django-ag-ui/compare/v0.143.0...v0.144.0
[0.143.0]: https://github.com/Artui/django-ag-ui/compare/v0.142.0...v0.143.0
[0.142.0]: https://github.com/Artui/django-ag-ui/compare/v0.141.0...v0.142.0
[0.141.0]: https://github.com/Artui/django-ag-ui/compare/v0.140.0...v0.141.0
[0.140.0]: https://github.com/Artui/django-ag-ui/compare/v0.139.0...v0.140.0
[0.139.0]: https://github.com/Artui/django-ag-ui/compare/v0.138.0...v0.139.0
[0.138.0]: https://github.com/Artui/django-ag-ui/compare/v0.137.0...v0.138.0
[0.137.0]: https://github.com/Artui/django-ag-ui/compare/v0.136.0...v0.137.0
[0.136.0]: https://github.com/Artui/django-ag-ui/compare/v0.135.0...v0.136.0
[0.135.0]: https://github.com/Artui/django-ag-ui/compare/v0.134.0...v0.135.0
[0.134.0]: https://github.com/Artui/django-ag-ui/compare/v0.133.0...v0.134.0
[0.133.0]: https://github.com/Artui/django-ag-ui/compare/v0.132.0...v0.133.0
[0.132.0]: https://github.com/Artui/django-ag-ui/compare/v0.131.0...v0.132.0
[0.131.0]: https://github.com/Artui/django-ag-ui/compare/v0.130.0...v0.131.0
[0.130.0]: https://github.com/Artui/django-ag-ui/compare/v0.129.0...v0.130.0
[0.129.0]: https://github.com/Artui/django-ag-ui/compare/v0.128.0...v0.129.0
[0.128.0]: https://github.com/Artui/django-ag-ui/compare/v0.127.0...v0.128.0
[0.127.0]: https://github.com/Artui/django-ag-ui/compare/v0.126.0...v0.127.0
[0.126.0]: https://github.com/Artui/django-ag-ui/compare/v0.125.0...v0.126.0
[0.125.0]: https://github.com/Artui/django-ag-ui/compare/v0.124.0...v0.125.0
[0.124.0]: https://github.com/Artui/django-ag-ui/compare/v0.123.0...v0.124.0
[0.123.0]: https://github.com/Artui/django-ag-ui/compare/v0.122.0...v0.123.0
[0.122.0]: https://github.com/Artui/django-ag-ui/compare/v0.121.0...v0.122.0
[0.121.0]: https://github.com/Artui/django-ag-ui/compare/v0.120.0...v0.121.0
[0.120.0]: https://github.com/Artui/django-ag-ui/compare/v0.119.0...v0.120.0
[0.119.0]: https://github.com/Artui/django-ag-ui/compare/v0.118.0...v0.119.0
[0.118.0]: https://github.com/Artui/django-ag-ui/compare/v0.117.0...v0.118.0
[0.117.0]: https://github.com/Artui/django-ag-ui/compare/v0.116.0...v0.117.0
[0.116.0]: https://github.com/Artui/django-ag-ui/compare/v0.115.0...v0.116.0
[0.115.0]: https://github.com/Artui/django-ag-ui/compare/v0.114.0...v0.115.0
[0.114.0]: https://github.com/Artui/django-ag-ui/compare/v0.113.1...v0.114.0
[0.113.1]: https://github.com/Artui/django-ag-ui/compare/v0.113.0...v0.113.1
[0.113.0]: https://github.com/Artui/django-ag-ui/compare/v0.112.0...v0.113.0
[0.112.0]: https://github.com/Artui/django-ag-ui/compare/v0.111.0...v0.112.0
[0.111.0]: https://github.com/Artui/django-ag-ui/compare/v0.110.0...v0.111.0
[0.110.0]: https://github.com/Artui/django-ag-ui/compare/v0.109.0...v0.110.0
[0.109.0]: https://github.com/Artui/django-ag-ui/compare/v0.108.0...v0.109.0
[0.108.0]: https://github.com/Artui/django-ag-ui/compare/v0.107.0...v0.108.0
[0.107.0]: https://github.com/Artui/django-ag-ui/compare/v0.106.0...v0.107.0
[0.106.0]: https://github.com/Artui/django-ag-ui/compare/v0.105.0...v0.106.0
[0.105.0]: https://github.com/Artui/django-ag-ui/compare/v0.104.0...v0.105.0
[0.104.0]: https://github.com/Artui/django-ag-ui/compare/v0.103.1...v0.104.0
[0.103.1]: https://github.com/Artui/django-ag-ui/compare/v0.103.0...v0.103.1
[0.103.0]: https://github.com/Artui/django-ag-ui/compare/v0.102.0...v0.103.0
[0.102.0]: https://github.com/Artui/django-ag-ui/compare/v0.101.0...v0.102.0
[0.101.0]: https://github.com/Artui/django-ag-ui/compare/v0.100.0...v0.101.0
[0.100.0]: https://github.com/Artui/django-ag-ui/compare/v0.99.0...v0.100.0
[0.99.0]: https://github.com/Artui/django-ag-ui/compare/v0.98.0...v0.99.0
[0.98.0]: https://github.com/Artui/django-ag-ui/compare/v0.97.1...v0.98.0
[0.97.1]: https://github.com/Artui/django-ag-ui/compare/v0.97.0...v0.97.1
[0.97.0]: https://github.com/Artui/django-ag-ui/compare/v0.96.0...v0.97.0
[0.96.0]: https://github.com/Artui/django-ag-ui/compare/v0.95.0...v0.96.0
[0.95.0]: https://github.com/Artui/django-ag-ui/compare/v0.94.0...v0.95.0
[0.94.0]: https://github.com/Artui/django-ag-ui/compare/v0.93.0...v0.94.0
[0.93.0]: https://github.com/Artui/django-ag-ui/compare/v0.92.0...v0.93.0
[0.92.0]: https://github.com/Artui/django-ag-ui/compare/v0.91.1...v0.92.0
[0.91.1]: https://github.com/Artui/django-ag-ui/compare/v0.91.0...v0.91.1
[0.91.0]: https://github.com/Artui/django-ag-ui/compare/v0.90.0...v0.91.0
[0.90.0]: https://github.com/Artui/django-ag-ui/compare/v0.89.0...v0.90.0
[0.89.0]: https://github.com/Artui/django-ag-ui/compare/v0.88.1...v0.89.0
[0.88.1]: https://github.com/Artui/django-ag-ui/compare/v0.88.0...v0.88.1
[0.88.0]: https://github.com/Artui/django-ag-ui/compare/v0.87.0...v0.88.0
[0.87.0]: https://github.com/Artui/django-ag-ui/compare/v0.86.0...v0.87.0
[0.86.0]: https://github.com/Artui/django-ag-ui/compare/v0.85.0...v0.86.0
[0.85.0]: https://github.com/Artui/django-ag-ui/compare/v0.84.0...v0.85.0
[0.84.0]: https://github.com/Artui/django-ag-ui/compare/v0.83.0...v0.84.0
[0.83.0]: https://github.com/Artui/django-ag-ui/compare/v0.82.0...v0.83.0
[0.82.0]: https://github.com/Artui/django-ag-ui/compare/v0.81.0...v0.82.0
[0.81.0]: https://github.com/Artui/django-ag-ui/compare/v0.80.0...v0.81.0
[0.80.0]: https://github.com/Artui/django-ag-ui/compare/v0.79.0...v0.80.0
[0.79.0]: https://github.com/Artui/django-ag-ui/compare/v0.78.0...v0.79.0
[0.78.0]: https://github.com/Artui/django-ag-ui/compare/v0.77.0...v0.78.0
[0.77.0]: https://github.com/Artui/django-ag-ui/compare/v0.76.0...v0.77.0
[0.76.0]: https://github.com/Artui/django-ag-ui/compare/v0.75.0...v0.76.0
[0.75.0]: https://github.com/Artui/django-ag-ui/compare/v0.74.0...v0.75.0
[0.74.0]: https://github.com/Artui/django-ag-ui/compare/v0.73.0...v0.74.0
[0.73.0]: https://github.com/Artui/django-ag-ui/compare/v0.72.0...v0.73.0
[0.72.0]: https://github.com/Artui/django-ag-ui/compare/v0.71.0...v0.72.0
[0.71.0]: https://github.com/Artui/django-ag-ui/compare/v0.70.0...v0.71.0
[0.70.0]: https://github.com/Artui/django-ag-ui/compare/v0.69.1...v0.70.0
[0.69.1]: https://github.com/Artui/django-ag-ui/compare/v0.69.0...v0.69.1
[0.69.0]: https://github.com/Artui/django-ag-ui/compare/v0.68.3...v0.69.0
[0.68.3]: https://github.com/Artui/django-ag-ui/compare/v0.68.2...v0.68.3
[0.68.2]: https://github.com/Artui/django-ag-ui/compare/v0.68.1...v0.68.2
[0.68.1]: https://github.com/Artui/django-ag-ui/compare/v0.68.0...v0.68.1
[0.68.0]: https://github.com/Artui/django-ag-ui/compare/v0.67.0...v0.68.0
[0.67.0]: https://github.com/Artui/django-ag-ui/compare/v0.66.0...v0.67.0
[0.66.0]: https://github.com/Artui/django-ag-ui/compare/v0.65.0...v0.66.0
[0.65.0]: https://github.com/Artui/django-ag-ui/compare/v0.64.0...v0.65.0
[0.64.0]: https://github.com/Artui/django-ag-ui/compare/v0.63.0...v0.64.0
[0.63.0]: https://github.com/Artui/django-ag-ui/compare/v0.62.0...v0.63.0
[0.62.0]: https://github.com/Artui/django-ag-ui/compare/v0.61.0...v0.62.0
[0.61.0]: https://github.com/Artui/django-ag-ui/compare/v0.60.0...v0.61.0
[0.60.0]: https://github.com/Artui/django-ag-ui/compare/v0.59.0...v0.60.0
[0.59.0]: https://github.com/Artui/django-ag-ui/compare/v0.58.0...v0.59.0
[0.58.0]: https://github.com/Artui/django-ag-ui/compare/v0.57.0...v0.58.0
[0.57.0]: https://github.com/Artui/django-ag-ui/compare/v0.56.0...v0.57.0
[0.56.0]: https://github.com/Artui/django-ag-ui/compare/v0.55.0...v0.56.0
[0.55.0]: https://github.com/Artui/django-ag-ui/compare/v0.54.0...v0.55.0
[0.54.0]: https://github.com/Artui/django-ag-ui/compare/v0.53.0...v0.54.0
[0.53.0]: https://github.com/Artui/django-ag-ui/compare/v0.52.0...v0.53.0
[0.52.0]: https://github.com/Artui/django-ag-ui/compare/v0.51.0...v0.52.0
[0.51.0]: https://github.com/Artui/django-ag-ui/compare/v0.50.0...v0.51.0
[0.50.0]: https://github.com/Artui/django-ag-ui/compare/v0.49.0...v0.50.0
[0.49.0]: https://github.com/Artui/django-ag-ui/compare/v0.48.0...v0.49.0
[0.48.0]: https://github.com/Artui/django-ag-ui/compare/v0.47.0...v0.48.0
[0.47.0]: https://github.com/Artui/django-ag-ui/compare/v0.46.0...v0.47.0
[0.46.0]: https://github.com/Artui/django-ag-ui/compare/v0.45.0...v0.46.0
[0.45.0]: https://github.com/Artui/django-ag-ui/compare/v0.44.0...v0.45.0
[0.44.0]: https://github.com/Artui/django-ag-ui/compare/v0.43.0...v0.44.0
[0.43.0]: https://github.com/Artui/django-ag-ui/compare/v0.42.0...v0.43.0
[0.42.0]: https://github.com/Artui/django-ag-ui/compare/v0.41.0...v0.42.0
[0.41.0]: https://github.com/Artui/django-ag-ui/compare/v0.40.0...v0.41.0
[0.40.0]: https://github.com/Artui/django-ag-ui/compare/v0.39.0...v0.40.0
[0.39.0]: https://github.com/Artui/django-ag-ui/compare/v0.38.0...v0.39.0
[0.38.0]: https://github.com/Artui/django-ag-ui/compare/v0.37.0...v0.38.0
[0.37.0]: https://github.com/Artui/django-ag-ui/compare/v0.36.0...v0.37.0
[0.36.0]: https://github.com/Artui/django-ag-ui/compare/v0.35.0...v0.36.0
[0.35.0]: https://github.com/Artui/django-ag-ui/compare/v0.34.0...v0.35.0
[0.34.0]: https://github.com/Artui/django-ag-ui/compare/v0.33.1...v0.34.0
[0.33.1]: https://github.com/Artui/django-ag-ui/compare/v0.33.0...v0.33.1
[0.33.0]: https://github.com/Artui/django-ag-ui/compare/v0.32.0...v0.33.0
[0.32.0]: https://github.com/Artui/django-ag-ui/compare/v0.31.0...v0.32.0
[0.31.0]: https://github.com/Artui/django-ag-ui/compare/v0.30.0...v0.31.0
[0.30.0]: https://github.com/Artui/django-ag-ui/compare/v0.29.0...v0.30.0
[0.29.0]: https://github.com/Artui/django-ag-ui/compare/v0.28.2...v0.29.0
[0.28.2]: https://github.com/Artui/django-ag-ui/compare/v0.28.1...v0.28.2
[0.28.1]: https://github.com/Artui/django-ag-ui/compare/v0.28.0...v0.28.1
[0.28.0]: https://github.com/Artui/django-ag-ui/compare/v0.27.1...v0.28.0
[0.27.1]: https://github.com/Artui/django-ag-ui/compare/v0.27.0...v0.27.1
[0.27.0]: https://github.com/Artui/django-ag-ui/compare/v0.26.3...v0.27.0
[0.26.3]: https://github.com/Artui/django-ag-ui/compare/v0.26.2...v0.26.3
[0.26.2]: https://github.com/Artui/django-ag-ui/compare/v0.26.1...v0.26.2
[0.26.1]: https://github.com/Artui/django-ag-ui/compare/v0.26.0...v0.26.1
[0.26.0]: https://github.com/Artui/django-ag-ui/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/Artui/django-ag-ui/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/Artui/django-ag-ui/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/Artui/django-ag-ui/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/Artui/django-ag-ui/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/Artui/django-ag-ui/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/Artui/django-ag-ui/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/Artui/django-ag-ui/compare/v0.18.1...v0.19.0
[0.18.1]: https://github.com/Artui/django-ag-ui/compare/v0.18.0...v0.18.1
[0.18.0]: https://github.com/Artui/django-ag-ui/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/Artui/django-ag-ui/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/Artui/django-ag-ui/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/Artui/django-ag-ui/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/Artui/django-ag-ui/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/Artui/django-ag-ui/compare/v0.12.1...v0.13.0
[0.12.1]: https://github.com/Artui/django-ag-ui/compare/v0.12.0...v0.12.1
[0.12.0]: https://github.com/Artui/django-ag-ui/compare/v0.11.1...v0.12.0
[0.11.1]: https://github.com/Artui/django-ag-ui/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/Artui/django-ag-ui/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/Artui/django-ag-ui/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/Artui/django-ag-ui/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/Artui/django-ag-ui/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/Artui/django-ag-ui/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/Artui/django-ag-ui/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/Artui/django-ag-ui/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/Artui/django-ag-ui/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/Artui/django-ag-ui/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/Artui/django-ag-ui/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/Artui/django-ag-ui/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/Artui/django-ag-ui/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Artui/django-ag-ui/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/Artui/django-ag-ui/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/Artui/django-ag-ui/releases/tag/v0.1.0
