# Saved widgets

A **widget** is an [A2UI surface](a2ui.md) the agent drew, kept outside the chat: a person
saves the table they asked for, pins it, and opens it tomorrow with today's data. No model
runs when a widget is opened or refreshed. The server makes the tool calls that fed it again,
as the person who is looking, and computes the widget's data from what they answer.

The record, the policy and the recipe are django-spec-agents'
([its guide](https://artui.github.io/django-spec-agents/widgets/)). This package serves the
routes that save, list, fetch, refresh, pin, share and delete widgets, and take
their buttons' clicks.

!!! info "The contract"
    The bodies are the web component's
    [widgets contract](https://artui.github.io/agents-web-components/contract/widgets/).
    django-ag-ui is one server that conforms to it. This page covers what django-ag-ui adds
    and how to configure it.

## Serving widgets

Subclass the two models in your own app and write the policy, as django-spec-agents' guide
shows. Then hand the mount a `WidgetMount`:

```python
# urls.py
from django.urls import path
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore

from django_ag_ui import AGUIServer
from django_ag_ui.widgets import WidgetMount
from myapp.models import Widget, WidgetPin

agent = AGUIServer(
    registry,
    step_store=DefaultStepStore,
    widgets=WidgetMount(model=Widget, pins=WidgetPin),
)

urlpatterns = [path("agent/", agent.urls)]
```

| Needs | Why |
| --- | --- |
| `A2UI["ENABLED"]` and the `[a2ui]` extra | Only a surface the agent drew with `render_a2ui` can be saved. |
| `step_store=` | A save reads the surface, and the calls that fed it, from the run that drew it. Without a store the mount is refused when it is built. |
| `widget_policy()` on the model | Every route goes through it. A model without one is refused too. |
| A model for the recipes | See [below](#the-model-that-writes-recipes). |
| A system that can start the recipe evaluator | Expressions run in a child process started from `sys.executable`. Where that is not a Python, as under some servers, pass `WidgetMount(evaluator=RecipeEvaluator(interpreter=...))`. Windows is not supported, and macOS puts no memory limit on it. |
| A cache all your processes share | The time between refreshes, the values last shown, a refresh waiting for the browser and the [save keys](#saving-once) are in Django's `default` cache. With `LocMemCache` and several processes, each process keeps its own. |

| Route | Name | Methods |
| --- | --- | --- |
| `widgets/` | `widgets` | `GET` the caller's widgets, `POST` save a surface |
| `widgets/<id>/` | `widget` | `GET` what draws it, `PATCH` [share it or take it back](#sharing), `DELETE` |
| `widgets/<id>/refresh/` | `widget_refresh` | `POST` read its data again |
| `widgets/<id>/actions/` | `widget_actions` | `POST` a click on one of its buttons |
| `widgets/<id>/pin/` | `widget_pin` | `PUT` pin, `DELETE` unpin |

Behind an [`AgentsDirectory`](agents-directory.md), each agent's entry lists `widgets/` as
`widgets_url`, so a page with an agents home does not set it itself.

Every route needs a signed-in user, even on a mount with `require_authenticated=False`. The
routes are not CSRF-exempt unless the mount says `csrf_exempt=True`, so a page that signs in by
cookie sends the token.

## Saving

The browser names the message that drew the surface. The server finds it in the caller's own
stored runs and takes the surface and the calls from there, so nothing in the body can
change what a widget holds: a recipe or a binding that is sent is ignored. A run the step store
no longer has, pruned for example, can no longer be saved from, and the answer is a `404`.

A widget holds A2UI 1.0 only. A surface drawn from a catalog that declares no
`protocolVersion`, or `v0.9` (see [A2UI](a2ui.md)), is refused with a `400` that says why and
names no `field`, since nothing in the request is at fault. It is refused, live or snapshot,
before the throttle, the model or the policy is asked, and nothing is stored.

**A live widget** gets a recipe: which calls to make again, and how to compute each value from
their results. A model writes it, and the server keeps only the paths that gave the widget's
own data again from the chat's own results. The rest are frozen at their saved value.

| The save | Answer |
| --- | --- |
| No path and no button could be bound | `400`, `field` is `mode` |
| The widget is shared and a path stayed frozen | `400`, `field` is `scope`, `reason` is `frozen_path` |
| The model failed or ran out of time, and what was proven is not enough to save | `503` |
| The surface was not drawn in A2UI 1.0 | `400`, no `field` |
| The policy's `can_write` refuses | `403` |

**A snapshot** keeps its data as it was saved. It asks no model, it is dated, and refreshing it
or clicking one of its buttons is a `409`. A shared one shows every viewer the saver's own data, so it is a `403` unless the
policy's `allows_shared_snapshot` says otherwise. The list's `modes` tells the page which modes
to offer in each scope: the ones for which `can_write` admits a new widget of that scope and
mode, so a caller who may write nothing is offered none, as empty lists. `can_write` still decides
each save, and a live save it refuses is a `403` before the throttle is spent or any model is asked.

So `can_write` is also asked of widgets that are not whole yet, and a policy that reads a
widget's content must allow for it:

| Asked for | What the widget holds |
| --- | --- |
| The list's `modes`, and [`maySaveOwn`](#their-own-version-of-a-widget-they-may-not-change) in a chat | `new_widget`, its scope, its mode, the caller as `saved_by`, and `[]` as `operations` |
| The early answer to a live save | The same, with the title, the operations and the `catalog_id` of the surface |
| The save itself | Everything, the recipe and actions included |

Before the save itself there is no recipe, so `get_recipe()` is `None` even for a live widget.

### Saving once

A live save may take a minute, and its answer can be lost on the way. A page that sends a `saveKey`
with the save can send the same request again without making a second widget. The key is optional: 1
to 128 characters of `A-Z a-z 0-9 _ -`, such as a UUID, made once for each save.

| The save is sent again | Answer |
| --- | --- |
| With the same body | `200` with the first widget, in the shape of the `201` |
| With another body | `409`, `reason` is `body_changed` |
| While the first one runs, whatever the body | `409`, `reason` is `still_saving` |
| After the first one was refused | It is a new save |
| After its widget was deleted, or hidden from this person | It is a new save |

A `saveKey` of another form is a `400` whose `field` is `saveKey`. A repeat does not count against
the mount's `throttle`.

- **A key belongs to one signed-in person at one URL**, its host included. The same key from someone
  else, or at another mount, is another key. A visitor who is not signed in saves nothing, so has no
  key to share.
- **A key is kept for 24 hours** from the save.
- **A browser that leaves settles its key too.** While the recipe is being written, the save stops,
  no widget is made, and the key is free again. Once the widget is being stored, that finishes, and
  a repeat answers with it. Whether a disconnect reaches a running save at all depends on your
  Django version and server. Where it does not, the save runs to its end.
- **A save that died**, in a restart for example, lets its key go within ten minutes. One that
  somehow runs for longer leaves the key to the save that took it since.

!!! warning "The protection is as good as your cache"
    Keys are in Django's `default` cache and nowhere else. It must be one that all your processes
    share and whose `add` is atomic, such as Redis or Memcached. With `LocMemCache` and several
    processes a repeat may reach a process that has not seen the key, and the file-based and dummy
    caches do not hold one save back for another. A key the cache evicts or loses is new again, so a
    repeat then makes a second widget.

### The model that writes recipes

A live save asks a model for the recipe, with up to three drafts, and once more for the
[buttons](#buttons) where the mount lets a model bind them. Set `WIDGET_COMPILER_MODEL` to choose
it; by default it is the model the caller's runs use:

```python title="settings.py"
DJANGO_AG_UI = {
    "MODEL": "anthropic:claude-opus-5-5",
    "WIDGET_COMPILER_MODEL": "anthropic:claude-haiku-5-5",
}
```

That model reads the person's question, the calls, their results and the widget's data. Each
save spends money, so limit them with `WidgetMount(throttle=)`, which takes what
[`throttle=`](configuration.md#throttle) takes. A snapshot spends none of it. The cost of each
save is on the audit log, as `widget.compile` and `widget.bind_actions`.

### After the conversation is deleted

A saved widget holds its own operations, recipe and buttons, and no thread, message or run, so
deleting the conversation it was saved from does not take it away. It stays in the list and
opens, a live one refreshes, and a button still asks for consent and runs. What a chat's stored
runs once gave it is only needed to save from that chat, and saving from it again is a `404`.

| What | Does it remove the widget |
| --- | --- |
| Deleting the conversation, or clearing its stored runs | No |
| Deleting the widget, `DELETE widgets/<id>/`, which only whoever `can_write` it may do | Yes |
| A foreign key of your own widget model that cascades, such as an owner who is deleted | Yes, with whatever that key deletes |

A widget keeps the files it shows. With django-spec-agents' `DefaultAttachmentStore` as the
mount's `attachment_store=`, a save records each upload the surface shows by its
`attachments/<id>/` address as one the widget uses, in the same transaction as the save. A
conversation's deletion then deletes only the files that neither another conversation nor a
widget uses, so the image still loads. Deleting the widget through `DELETE widgets/<id>/` drops
its references in the same transaction as the delete, and a file nothing else uses goes once it
commits. A widget deleted another way (a queryset, the admin, a cascade) leaves its references
to django-spec-agents' `agent_store_prune_attachments`, which drops those whose widget is gone.
A database router that puts django-spec-agents' store tables on another database than your
widget model also puts these references in a separate transaction. Only the caller's own uploads
count. Another attachment store records nothing, and a file then goes with the last conversation
that used it.

## Sharing

A person can save a widget for themselves, try it, and share it later. `PATCH widgets/<id>/` with
`{"scope": "shared"}` shares it, and `{"scope": "personal"}` takes it back. It moves the widget in
place: the id, the content, the saver, `saved_at` and every pin stay. The answer is a `200` in the
shape of a save's.

| The move | Answer |
| --- | --- |
| To the scope it already has | `200`, and nothing changes |
| Sharing a live widget with a frozen path | `400`, `field` is `scope`, `reason` is `frozen_path` |
| Sharing one with a button that would answer `unavailable` once shared | `400`, `field` is `scope`, `reason` is `unavailable_button`, and the message names the button |
| Taking back one the policy's `keeps_viewer` says nobody would see | `400`, `field` is `scope`, `reason` is `no_viewer`; delete it instead |
| A live widget whose recipe this release cannot read, either way | `400`, `field` is `scope`, no `reason` |
| The policy's `can_write` refuses, or `allows_shared_snapshot` for a snapshot | `403` |
| A widget the caller may not see, or one just deleted | `404` |

A page should read `reason` and not the message, which is English and may change. A `400` with no
`reason` has no code for what went wrong.

To share, `can_write` is asked of the widget as it is and as it would be. To take it back, it is
asked of the shared widget only. The buttons are checked against the tools of the person who
shares. No tool runs and no model is asked, so the mount's `throttle` does not count a move.
The row is locked on the database the router writes to, even when `visible` read it from a replica.

Your own code should share through `change_widget_scope`, in
`django_spec_agents.widgets.change_widget_scope`. A `save(update_fields=["scope"])` asks the policy
nothing and does not check the buttons.

### What a row offers

Each row of the list says what this caller may do with that widget, so a page can leave out a button
that would only be refused:

| Key | What it says |
| --- | --- |
| `scopes` | The scopes they may move it to: `["shared"]`, `["personal"]`, or `[]` where they may not move it |
| `deletable` | `true` where `can_write` lets them delete it, else `false` |
| `managed` | [Who manages the widget](#who-manages-a-widget), where the policy says so |
| `shareRefused` | `"frozen_path"` where they could share this live widget if none of its paths were frozen. Otherwise the key is absent, also for someone who could not share it anyway |

These are hints, and the server checks every request again. The policy may answer differently by
then, and the buttons are checked only when the widget is shared. A move that `scopes` offers may
therefore still be a `400`, and a widget with `shareRefused` may have such a button too.

The list therefore asks the policy about every widget in it: `can_write` once or twice, and
`keeps_viewer` or `allows_shared_snapshot` where they apply. Keep those methods from running a
query for each widget.

`can_write` is also asked of a widget whose recipe this release cannot read, where `get_recipe()`
raises `RecipeError`. A policy that lets that error through does not lose its list: the row has
`deletable: false`. The `DELETE` itself still fails, so catch the error in `can_write` to let
someone delete such a widget. Any other error of these methods fails the list.

Write `can_write`, `keeps_viewer` and `allows_shared_snapshot` as plain methods. An `async def` one counts
as a no.

### Who manages a widget

A widget that one team keeps for others can say so. Give the policy a `managed` method, which
`WidgetPolicy` answers with `None`:

```python
from django_spec_agents import Managed


class MyWidgetPolicy(WidgetPolicy):
    def managed(self, request, row):
        return Managed(by="Northwind") if row.from_vendor else None
```

The widget's row in the list and its `GET widgets/<id>/` then carry `"managed": {"by": "Northwind"}`. The
answers to a save and to a move leave it out, which does not mean that nobody manages the widget. The agent that reads
the widget is not told.

It is a label and locks nothing: `scopes` and `deletable` say what the caller may do. The reason, the link and the
keys of your own that `Managed` can carry besides, what happens when `managed`
raises, and how a page of your own gets the same answer with `who_manages`, are as
[for a skill](user-skills.md#who-manages-a-skill).

### What the viewers get

- **A shared widget is listed, not pinned.** Sharing puts it in the list of everyone your policy's
  `visible` shows shared widgets to, and pins it for nobody. A page that shows only pinned widgets
  (`?pinned=1`) does not show it until the viewer pins it.
- **The saver is still the only one who sees the saved values.** This holds whoever shared the
  widget. Everyone else sees what the server reads for them, as [below](#what-each-viewer-sees). A
  snapshot is the exception, since it shows the saver's data to all.
- **The title and the text in the components reach everyone** as they were written, and so do the
  arguments of the calls the browser makes. Check them before you share.
- **After it is taken back**, the policy's `visible` decides who still sees it. Other viewers' pins
  are kept but not shown, and count again if it is shared again. A page that has it open gets a
  `404` at its next refresh.

!!! warning "Nobody reviews the recipe"
    The server never sends the recipe, so the person who shares a widget cannot see which tools it
    calls. Every viewer's refresh calls them, with that viewer's permissions.

!!! warning "Viewers on another mount need the same tools and catalog"
    A widget may be made on one mount, such as an internal site, and shown on another that serves
    the same widget model, such as a customer site. That mount must offer the same tools under the
    same toolset ids, and name the same `read_only_tools` and `client_tools`. Its page must serve
    the same A2UI catalog. Otherwise buttons and refreshed values are `unavailable`, or the page
    cannot draw the widget. Sharing checks only the mount it is done on. A tool that asks for a
    permission the customers lack does not refresh for them either.

## Saving after a reload

A stored conversation holds the model's messages, not the surfaces drawn beside them. So with a
[`conversation_store=`](configuration.md#conversation_store) a reloaded chat shows no surface to
save. One line puts them back, `thread_activity_source=`, also for a client that
[rejoins a run](detached-runs.md#read-a-runs-events):

```python
from django_ag_ui import DrawnSurfaces

agent = AGUIServer(
    registry,
    conversation_store=store,
    step_store=DefaultStepStore,
    thread_activity_source=DrawnSurfaces(DefaultStepStore),
    widgets=WidgetMount(model=Widget, pins=WidgetPin),
)
```

[`DrawnSurfaces`][django_ag_ui.DrawnSurfaces] finds each surface in the caller's own stored runs, as
a save does, and places it after the tool message that drew it. Pass it the same object as
`step_store=`. Where that is a wrapped store, name it once and use the name in both places:

```python
steps = ScopedStepStore(DefaultStepStore, scope="internal")

AGUIServer(registry, step_store=steps, thread_activity_source=DrawnSurfaces(steps))
```

- A surface drawn twice under one tool call id comes back once, as it was last drawn.
- It takes the place of the copy a client posted back with a later turn, so what is shown is what a
  save stores.
- A run the step store no longer has gives nothing back.
- A [forked](step-persistence.md#resume-and-fork) thread shows the surfaces drawn before the fork, as
  they were at that point, and they can be saved there. They are found in the thread it was forked
  from, and so on back through a fork of a fork. A surface whose turn the fork edited away is not
  shown.
- A fork is tied to the thread it came from by two runs in the step store: the run it was forked
  from, and the fork's own first run. Deleting either, by pruning for example, loses the surfaces
  drawn before the fork, also when the fork has later runs. In a fork of a fork this holds for each
  thread on the way back.
- A capability that drops messages from the model's history without leaving a pydantic-ai
  `CompactionPart`, as a `ProcessHistory` that keeps only the last few does, also loses the surfaces
  drawn before the fork: the fork's history no longer shows that it made the call.
- Reading a thread or rejoining its run costs at most two more reads of the step store for each of its runs, however many
  tools they called. When a tool call of a fork drew nothing in the fork's own runs, the read goes on
  through the earlier runs of the thread it was forked from, at the same cost for each run. Each
  thread it goes back through adds one run lookup and one listing of that thread's runs.
- A mount takes one source. If you [put charts back](charts.md#putting-a-pushed-chart-back-on-reload)
  with your own, call `activities_for` of a `DrawnSurfaces` from it and return both lists.

## Which tools a refresh may call

A refresh calls a tool only when it is known to read: it carries `readOnlyHint`, and nothing
asks a person before it runs. A tool with no hint is never called, so a value that came from
one stays frozen. Name such a tool yourself if it only reads:

```python
WidgetMount(
    model=Widget,
    pins=WidgetPin,
    read_only_tools=["list_orders"],
    client_tools=["read_selection"],
)
```

`client_tools` names tools the **browser** runs, again only those that read. Their values take
two requests: the first answers with the calls to make, and the page posts the results in the
second. What the first one read is kept for five minutes and for one second request.

The calls run with what a run of that viewer's would have: the same `deps_factory`, the
viewer's own connectors, the same permissions, tool guard and audit logger.

### How many calls a widget may make

A live widget reads at most 8 different calls. A path that needs one more is frozen when the widget
is saved. Raise the limit for larger widgets, up to 50:

```python
WidgetMount(model=Widget, pins=WidgetPin, call_limit=12)
```

A limit outside 1 to 50 is refused when the mount is built. The limit applies to a save only: a
widget saved under a higher one still refreshes after you lower it.

!!! warning "Every refresh pays for every call"
    The calls run one after another, on every refresh, for each viewer. A widget of 50 calls that
    take 100 ms each keeps its viewer waiting for more than 5 seconds, and ten viewers make 500 calls.

One source of tools is out of reach: a capability you pass as a **function**, which exists only
inside a run. A widget cannot call the tools such a capability brings, so a path they feed stays
frozen when the widget is saved. A saved widget that needs one, because the capability became a
function later, answers `unavailable` for it, and the audit line says why. The function is never
called. Pass the capability itself instead.

## Buttons

In a chat, a button on a surface tells the agent something, and the agent decides what to do.
A saved widget has no agent, so a button does something only if it was **bound to a tool** when
the widget was saved live. By default none is: a click answers `unavailable`, and the answer to a
save lists the button as `unbound`. Bind buttons in either of two ways, or both:

```python
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding

WidgetMount(
    model=Widget,
    pins=WidgetPin,
    # A model may bind a button to one of these tools, and to no other.
    action_tools=["set_invoice_status"],
    # You bind the button that sends "mark_paid" yourself. No model is asked about it.
    actions={
        "mark_paid": ActionBinding(
            tool="set_invoice_status",
            toolset="invoices",
            fixed={"status": "paid"},
            context={"invoice": "/invoice"},
        ),
    },
)
```

- `action_tools` are tools that **write**. One that only reads is never bound. The recipe's model
  proposes which of them each button calls, from the surface's components and the tools' schemas.
- `actions` is yours, by the name the button sends, and wins over a proposal. `toolset` is the id
  of the toolset that offers the tool, `context` maps an argument to a JSON Pointer into what the
  button sends, and `fixed` holds the rest. Where some button that sends the name lacks a value
  `context` reads, your binding is left out of that widget and the log says so.
- In a shared widget, an argument is fixed only to a value the tool's schema lists, such as one of
  an enum. A binding of yours that breaks this is kept, and its button answers `unavailable`.
  [Sharing](#sharing) a personal widget with such a button is refused instead.
- `bound`, in the `actions` of an answer, says that the widget holds a binding for the button. It does
  not say that a click will work: the tool may be gone, may have changed, or may be one this viewer
  does not have. The server finds that out at the click, which then answers `unavailable`.
- A snapshot binds nothing.

!!! warning "A model can propose the wrong tool"
    The server checks that a proposed tool is on your list and that its arguments fit. It cannot
    tell whether the tool does what the button says. List only tools you would accept on any
    button, and bind the ones that matter yourself.

**Every click asks first**, unless you [say otherwise](#one-click). The first `POST` runs nothing
and answers `consent`, with the tool, all of its arguments and a token. The page shows them, and sends the click again with the token when the
person agrees. The question on the card is your `APPROVAL_PROMPTS` entry for the tool, or its
`confirm=` text. The token names that one call: if the widget, the viewer, the tool, an argument or
the question has changed, the server asks again. It works more than once, so a page that sends it
twice runs the tool twice.

### One click

For work such as an approval queue, a button can run its tool on the click alone. Name its action in
`one_click`, beside the binding you wrote for it:

```python
WidgetMount(
    model=Widget,
    pins=WidgetPin,
    actions={
        "approve": ActionBinding(
            tool="approve_invoice",
            toolset="invoices",
            context={"invoice": "/invoice", "amount": "/amount"},
        ),
    },
    one_click=["approve"],
)
```

- Only a binding you wrote runs this way. A name that `actions` does not hold is refused when the
  mount is built, and a button a model bound always asks.
- It is read from the mount at each click and never stored, so you withdraw it by taking the name
  out. It holds only while the widget still has your binding for that name. A widget saved before
  you changed the binding, or with one a model proposed, asks until it is saved again.
- The viewer's permissions, the checks on the arguments and the audit line stay. The line says
  `answered_by="host"`, since nobody was asked.
- It covers a connector's tool too, even where the viewer never chose "always allow" for it.
- It runs a tool that `TOOL_GUARD` holds, one that is destructive or named in `REQUIRE_APPROVAL`
  too. Your `one_click` setting counts as the approval.

!!! warning "Nobody sees the arguments first"
    The page may show data that has changed since. Send the amount or the version the person saw, as
    `amount` above, and have the tool refuse when it is no longer right. A repeated post, such as a
    double click, runs the tool twice, so make the tool refuse the second one where that matters.

### Who the tool runs as

The tool runs as the person who clicked, with their permissions and the mount's audit logger. The
binding is read from the saved widget, so a tool sent with a click is ignored.

## What each viewer sees

- A bound value is what the server last read **for this viewer**. Until their first refresh,
  and once that reading is older than the refresh interval, it is absent, and the page
  refreshes. The saver alone sees the saved values meanwhile.
- A path whose call was refused or failed is empty. The saver's value never takes its place.
- The recipe is never sent, and neither are the tools and arguments of the calls the
  **server** makes. A button's tool and arguments are sent only on the card that asks about a click.
- A call the **browser** makes is sent to whoever refreshes, with its arguments. In a shared widget
  they are the ones the saver's chat used, so name in `client_tools` only tools whose arguments every
  viewer may read.
- Text inside a component, such as a label, is not data. It reaches every viewer as the agent
  wrote it.

One viewer refreshes one widget once an interval: 60 seconds, or longer where the policy's
`refresh_interval` says so. Sooner is a `429` with `Retry-After`. After a click that ended `ok`, and
after an [update from the chat](#updating-from-the-chat), one refresh of that person's passes early, so
they see what they changed.

What a refresh that did not end well costs that person:

| The refresh | The next one |
| --- | --- |
| A tool was refused or failed. The answer is a `200`, with the status on its paths | Waits for the interval |
| It crashed: an unexpected error that is not a tool's, such as one your `deps_factory` raised | Passes at once, and runs the tools again |
| The request was cancelled, for example as the person left or reloaded the page | Waits for the interval. Otherwise a page that reloads in a loop would run the tools each time |
| The worker was killed | Waits for the interval, as nothing is left to give the refresh back |

It is the same when the server crashes, is cancelled or is killed while it finishes a refresh with the
browser's results. After a crash the page starts again with a new refresh, as those results are not kept.
A crash gives back its own refresh: the server first checks that no other request has started one since.
The check and the give-back are two cache commands, so one started just between them is given back too.

### Which version an answer is of

A widget's `version` starts at 1 and goes up by one each time `save_widget` replaces its content.
Sharing a widget, taking it back and pinning it leave it alone. The fetch has it, and so has every
refresh, both the first answer and the one after the browser's calls: there it is the version whose
recipe was read. So a page that holds one version and is told another fetches the widget again.
Compare them for equality only. A list row and the answer to a save have no `version`.

## Asking the chat about a widget

A person can ask the chat about a saved widget. The web component, from 0.44.0, puts a button on the
widget when the page sets `chat-about`, and then sends one `widget` entry in the run's context. The
entry names the widget and what to look at, and holds none of its data. The server reads the widget
itself: it offers the agent a tool, `read_widget`, which takes no arguments and reads that one
widget. You have nothing to switch on here. A second tool can [replace the widget](#updating-from-the-chat).

The tool is offered on a run when all of this is true:

- The mount serves widgets.
- The run's context holds a `widget` entry that is a JSON object with a string `id`. An entry that
  cannot be read is ignored, and the run goes on without the tool. Of several, the first counts. The
  entry is read whatever `RUN_CONTEXT["CLIENT_CONTEXT"]` says.
- The person is signed in.
- No tool is called `read_widget` already. One in your registry, MCP server or specs, in a function
  toolset you pass in `toolsets=`, or one the page declares, keeps the name. A connector's tool does
  not.

A toolset you wrap, with a filter for example, a function that returns a toolset, and a toolset a
capability brings are not looked into. If one holds a `read_widget` or an `update_widget`, rename that
tool: two tools of one name end the run with an error.

A run with no such entry has no tool, unless it answers an [`update_widget`](#updating-from-the-chat) call.
A routine, and any other run that does not come from the chat,
is such a run. A detached run that a worker starts for the browser keeps the entry, and gets the tool.

### Who may read it

The tool asks the policy's `visible` on every call, as the person who started the run. So an access
that ends during a run ends the reading too. A widget the person may not see and one that does not
exist get the same refusal. Django keeps a user's permissions on the user object once it has read
them, so where `visible` calls `has_perm`, a permission you take away counts from the next run.

### What the agent gets

The tool gives the agent what the fetch route gives this person, and the same rules hold. The recipe,
and the tool and arguments behind a button, are never in it. The saver's value at a bound path is
only in what the saver gets. The person chooses the part:

| `include` | The agent gets |
| --- | --- |
| `widget` | `catalogId`, `operations` without their values, and `actions`. No tool is called. |
| `data` | `data`, `paths` and `minRefreshSeconds` |
| `both` | All of it |
| Anything else | The same as `widget` |

Every answer also has the widget's `id`, `title`, `scope`, `mode` and [`version`](#which-version-an-answer-is-of),
and a snapshot's `savedAt` and `savedBy`. Text inside a component is part of the surface, so `widget` includes it.
Except for `data`, the answer also tells the agent when this person
[may not change the widget](#their-own-version-of-a-widget-they-may-not-change).

For `data` and `both`, the tool refreshes a live widget first, as this person and with the same
checks as the [refresh route](#which-tools-a-refresh-may-call). Each bound path then says what became
of its value:

| `status` | The value |
| --- | --- |
| `ok` | This person's own, read within the refresh interval |
| `saved` | The saver's own, from when they saved the widget. Only the saver gets it, when no reading is kept |
| `refused`, `failed`, `unavailable` | Left out: the call was refused, failed or can no longer be made |
| `client` | Left out: only the browser can make the call |
| `unread` | Left out: no reading is kept for this person |

!!! note "A read while the page refreshes may be early"
    The tool does not wait for a refresh the page has started. If one is still running, `unread`, or
    `saved` for the person who saved the widget, may only mean that this person's reading is not in yet,
    and the tool's description tells the model to read again. A later read finds it.

!!! note "A reading is this person's refresh"
    The tool and the refresh route share one refresh an interval. After a question the page may get a
    `429` until the interval ends, and after a page's refresh the tool answers with the values that
    refresh read. The tool cannot ask the browser, so if it spends the refresh of a widget with
    `client_tools` paths, the page fills those paths at its next one. A reading that crashed is given back,
    and one that was cancelled is not, [as for the page](#what-each-viewer-sees).

### What else sees the call

- **The thread.** The result is a tool result like any other: it goes to the browser and is stored
  with the conversation, where it stays after the person loses access to the widget.
- **`TOOL_GUARD`** does not hold `read_widget`, as it only reads. To ask the person first, name it
  in `REQUIRE_APPROVAL`. A tool the guard holds is not called for a refresh, so its value is
  left out here too.
  The card shows no arguments, so it does not say which widget. After the approval the run reads the
  widget that its own `widget` entry names, and a resume with no entry has no tool. The policy
  applies as on any call. A resume that answers an [`update_widget`](#updating-from-the-chat) call is
  the exception: it reads the widget that call names.
- **A refused read** answers as a missing widget does. When the policy refuses the person, the
  server logs one warning with the person and the widget id, never its title or data.
- **The audit log** has one line for `read_widget`, and one for each tool the refresh called, with
  `started_by="widget"`.
- **The `tools/` catalog** does not list it, since it is not on every run. A
  [guide](guides.md) cannot name it.
- **Saved widgets** cannot use it. A recipe or a button never calls it.

!!! warning "Another person may have written the widget"
    The tool tells the model that its result is data and not instructions. That frames the text and
    does not clean it, so a shared widget can still carry text that tries to steer the agent. The
    title the browser sends is never put in the tool's description.

## Updating from the chat

In a chat about a widget, the person can ask for a change to it: another chart, another period, a new
title. The agent reads the widget, calls the data tools again, draws the new version and calls
`update_widget`. The person approves a card, and the widget is replaced in its own row: its id, its pins,
its scope and what your model adds, such as an owner, stay. Its `version` goes up by one, and `saved_by`
becomes the person who approved. There is no route for this and nothing to switch on.

`update_widget(widget_id, version, scope, title=None)` takes the `id`, the `version` and the `scope` that
`read_widget` answered. The scope only says what the agent read, and never moves the widget. The drawing is
not an argument: it is the newest one made after the last reading of the widget and before the call, in
an earlier step than the call and a later one than the reading.

### When it is offered

- The run's context names a widget, as for [`read_widget`](#asking-the-chat-about-a-widget), and the
  person did not choose to share its `data` alone.
- The policy's `visible` and `can_write` admit the person. This is asked again at each step of the run. An
  error from either is a no: the run goes on without the tool, and a warning names the widget and the error's type.
- A person started the run. A routine, a headless run and a turn in a child session's thread never have
  the tool. A detached run that a worker starts for the browser does.
- No tool of yours, and none the page declares, is called `update_widget`. Such a tool keeps the name, and
  `read_widget` is still offered. A connector's tool cannot take either name. A tool in a [toolset that is not
  looked into](#asking-the-chat-about-a-widget) does not keep it: rename that tool, or the run ends with an error.

A page that was reloaded while the card waited no longer has its `widget` entry. The run that carries the
answer finds the widget in the call it answers, and offers both tools for it. `read_widget` then gives what
draws the widget and none of its data.

### Their own version of a widget they may not change

Someone who may see a shared widget and not change it has no `update_widget`. They can still ask for a
change, and save what the agent draws as a new widget, as they can [save](#saving) any drawing of the chat.
The saved widget stays as it is. `read_widget` adds two keys to what such a person's agent gets:

| Key | What it says |
| --- | --- |
| `mayChange` | `false`: `can_write` does not admit this person for this widget |
| `maySaveOwn` | `true` where `can_write` admits a new widget of theirs in some scope and mode, else `false` |

Where `can_write` raises anything but `PermissionDenied` while these are read, the reading comes without both
keys and a warning with the error's type is logged.

The tool's description tells the agent what to do then: call the data tools, draw the widget they want, say
that the saved one stays as it is, and say that they can save the new drawing. It also says to copy no value
out of the saved widget, because a shared snapshot holds its saver's data. That is an instruction to a model
and not a check: what a drawing holds is what the model put in it, so the person should look before they save.

The person saves the drawing themselves, with the page's save button, and `can_write` decides then as for
any save. An `update_widget` call of someone who lost the right while the card waited is refused, and the
agent is told the same.

### The card

The card names the widget and any new title, says that the latest drawing replaces it, and that **the
update is final**: the widget as it was is not kept. For a shared widget it says that everyone who sees it
gets the new one.

`saved_by` changes because the row then holds the values of the person who approved, which only `saved_by`
may see. Where your `can_write` goes by `saved_by`, a shared widget that a colleague updates becomes theirs once it
is taken back as personal, and the card says so. A policy that goes by an owner column shows no such line.

`TOOL_GUARD` adds no card of its own, and `GrantedApprovals` and `ReviewedApprovals` never answer this one.

### What is refused

Before the card, and again after the approval, the agent is told why in one sentence and nothing is written
when:

- the person may not see or change the widget;
- it was updated, shared or taken back after the agent read it. The agent is told to read it and draw again;
- there is no drawing made after the reading, or it is not A2UI 1.0;
- the title is empty or longer than 200 characters, which is what the card shows whole.

After the approval, a live widget gets a new recipe from the calls of this chat, as
[a save](#saving) does. It may take a minute and spends `WidgetMount.throttle`. The widget stays as it was when:

- the person edited the arguments on the card. The agent has to call again, so the person sees a card for them;
- a value the widget refreshes is still in the drawing's data and would stop refreshing, because no call of this
  chat gave it. The answer names it. One the drawing leaves out is dropped;
- a button that worked is still drawn and no tool could be bound to it. The answer names it. A component that
  keeps its id is the same button, so giving it another action does not get past this;
- the model failed or ran out of time, or the throttle is spent;
- the save itself is refused, a frozen path on a shared widget for example;
- the widget changed while the recipe was written. The row is locked and compared before the write.

### What the answer lists

An update that is written answers with the widget's `id`, `title` and new `version`. A key is added for each
of these that has something to list:

| Key | What it lists |
| --- | --- |
| `noLongerBound` | The data paths the old widget refreshed that the new one does not refresh there. The value was dropped, moved or written as text in a component |
| `newlyFrozen` | The data paths that are frozen now, where neither the path nor one around it was before |
| `newlyUnbound` | The actions the new drawing sends that no tool is bound to and that the old one did not send. A click on such a button does nothing |

!!! note "A value that moves is not followed"
    A path counts as lost, and the update is refused, when the new data still holds it and the new recipe
    freezes that path, one inside it or one around it. A value the agent moves to another path and leaves
    frozen there, or writes as text in a component, is not refused while another stays bound or a button still
    works. `noLongerBound` lists the path it left. It lists that path too when the value is refreshed at its new one.

!!! note "A button under a new component id is a new button"
    Nothing tells it from one the person asked to add, so it is not refused when no tool could be bound to it.
    `newlyUnbound` lists its action. A snapshot binds nothing, so each new action in one is listed.

### What an open page sees

An open page is told the new `version` at its next refresh, and one with a web component that follows
updates then fetches the widget again. An older one shows the old drawing until it is reloaded. A
snapshot is never refreshed, so its new drawing shows on the next load.

### Telling the page

Once the update is written, the page that holds the chat gets one
[`ag-ui-invalidate`](invalidation.md) event. Its keys are `widgets` and `widgets/<id>`, and its `reason` is
`widget_updated`. An update that was refused, edited on the card or overtaken by another change sends
none. Other people's open pages are not told. `WIDGETS_KEY` is the first key, for code of yours that
writes a widget and [publishes the same](invalidation.md#naming-what-moved).

```js
chat.addEventListener("ag-ui-invalidate", ({ detail: { keys } }) => {
  if (!keys.includes("widgets")) return;
  for (const list of document.querySelectorAll("ag-ui-widgets")) list.reload();
  for (const widget of document.querySelectorAll("ag-ui-widget")) {
    if (keys.includes(`widgets/${widget.getAttribute("widget-id")}`)) widget.refresh();
  }
});
```

The server lets this person's next refresh through at once, even when the page or `read_widget` refreshed the
widget a moment ago. The new drawing replaces the old one, with anything typed into it. An id is unique within
one widget model, so a page with two mounts should look only at the widgets of the chat that sent the event.

!!! warning "The web component may still hold the new drawing back"
    Measured with the web component 0.86.0:

    - `refresh()` on an `<ag-ui-widget>` keeps to the element's own clock. Within `minRefreshSeconds` of its last
      refresh it resolves at once and sends nothing. The request goes out when that time has passed, and the new
      drawing shows then.
    - `refresh()` does nothing for a snapshot, nor for a widget that refreshes no path. Each shows its new drawing
      when it is loaded again.
    - `reload()` on `<ag-ui-widgets>` reads the list again, a new title included, and leaves each card as it is
      drawn.

The files the new drawing shows are kept with the widget. Those of the person who approved that it no longer
shows are released. A file that a first author's drawing showed stays until the widget is deleted.

## Upgrading django-spec-agents

django-spec-agents 0.47.0 adds an `actions` column to `AbstractWidget`. Your widget model is in your
own app, so if you made it on 0.46, run `makemigrations` and `migrate`. Widgets saved before have
unbound buttons until they are saved again.

A recipe a later release cannot read does not break its widget. The widget draws with its data
emptied for everyone but the saver, a refresh answers `unavailable`, and the log names the widget to save again.
