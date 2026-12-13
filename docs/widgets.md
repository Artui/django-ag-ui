# Saved widgets

A **widget** is an [A2UI surface](a2ui.md) the agent drew, kept outside the chat: a person
saves the table they asked for, pins it, and opens it tomorrow with today's data. No model
runs when a widget is opened or refreshed. The server makes the tool calls that fed it again,
as the person who is looking, and computes the widget's data from what they answer.

The record, the policy and the recipe are django-spec-agents'
([its guide](https://artui.github.io/django-spec-agents/widgets/)). This package serves the
routes that save, list, fetch, refresh, pin and delete widgets.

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
| A cache all your processes share | The time between refreshes, the values last shown and a refresh waiting for the browser are in Django's `default` cache. With `LocMemCache` and several processes, each process keeps its own. |

| Route | Name | Methods |
| --- | --- | --- |
| `widgets/` | `widgets` | `GET` the caller's widgets, `POST` save a surface |
| `widgets/<id>/` | `widget` | `GET` what draws it, `DELETE` |
| `widgets/<id>/refresh/` | `widget_refresh` | `POST` read its data again |
| `widgets/<id>/pin/` | `widget_pin` | `PUT` pin, `DELETE` unpin |

Every route needs a signed-in user, even on a mount with `require_authenticated=False`. The
routes are not CSRF-exempt unless the mount says `csrf_exempt=True`, so a page that signs in by
cookie sends the token.

## Saving

The browser names the message that drew the surface. The server finds it in the caller's own
stored runs and takes the surface and the calls from there, so nothing in the body can
change what a widget holds: a recipe or a binding that is sent is ignored. A run the step store
no longer has, pruned for example, can no longer be saved from, and the answer is a `404`.

**A live widget** gets a recipe: which calls to make again, and how to compute each value from
their results. A model writes it, and the server keeps only the paths that gave the widget's
own data again from the chat's own results. The rest are frozen at their saved value.

| The save | Answer |
| --- | --- |
| Nothing could be bound | `400`, `field` is `mode` |
| The widget is shared and a path stayed frozen | `400`, `field` is `scope` |
| The model failed or ran out of time, and what was proven is not enough to save | `503` |
| The policy's `can_write` refuses | `403` |

**A snapshot** keeps its data as it was saved. It asks no model, it is dated, and refreshing it
is a `409`. A shared one shows every viewer the saver's own data, so it is a `403` unless the
policy's `allows_shared_snapshot` says otherwise. The list's `modes` tells the page which modes
the caller may save in each scope.

### The model that writes recipes

A live save asks a model once, with up to three drafts. Set `WIDGET_COMPILER_MODEL` to choose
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
save is on the audit log, as `widget.compile`.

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

## What each viewer sees

- A bound value is what the server last read **for this viewer**. Until their first refresh,
  and once that reading is older than the refresh interval, it is absent, and the page
  refreshes. The saver alone sees the saved values meanwhile.
- A path whose call was refused or failed is empty. The saver's value never takes its place.
- The recipe is never sent, and neither are the server's tools and arguments.
- Text inside a component, such as a label, is not data. It reaches every viewer as the agent
  wrote it.

One viewer refreshes one widget once an interval: 60 seconds, or longer where the policy's
`refresh_interval` says so. Sooner is a `429` with `Retry-After`.

## Upgrading django-spec-agents

A recipe a later release cannot read does not break its widget. The widget draws with its data
emptied for everyone but the saver, a refresh answers `unavailable`, and the log names the widget to save again.
