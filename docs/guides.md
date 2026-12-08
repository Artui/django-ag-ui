# Guides

A guide is an operator-written procedure for one task, shipped with your code as an
Agent Skills `SKILL.md`. django-spec-agents reads and selects them
([`Guides`][django_spec_agents.guides.Guides]); `AGUIServer(guides=)` offers them on every
run, picked by the page the user is on and the tools the run has. A guide's body is an
instruction, never a grant: it cannot give the model a tool the run lacks.

```python
from django_spec_agents.guides import load_app_guides

server = AGUIServer(
    registry,
    model="anthropic:claude-sonnet-4-5",
    guides=load_app_guides(),  # every installed app's guides/<name>/SKILL.md
    guide_client_tools=["drag_to_slot", "navigate_to_route"],
)
```

## What a run offers

Each run builds its guides once, before the model is called:

- **By route.** The web component's `place` context entry carries the page's `route_id`
  (agents-web-components 0.25.0 and later). A guide whose `routes` miss it is withheld; a
  guide with no routes is offered everywhere. The claim is read whatever
  `RUN_CONTEXT["CLIENT_CONTEXT"]` says, and it is untrusted: it can only narrow what is
  offered. With no claim (no place entry, a withheld place, no `route_id`, an unreadable
  entry), routed guides go to the catalog and none loads.
- **By tool.** A guide that names tools is offered only when the run has every one of them,
  by exact name. A run has the host's own tools (the registry, the MCP bridge, the specs and
  function toolsets), `read_attachment` only when an `attachment_store` is configured,
  `render_a2ui` only when A2UI is on and the run renders it, and the client tools the
  request declares in `RunAgentInput.tools`. Connector tools carry a per-tenant prefix, so a
  guide cannot name them.
- **Loaded or deferred.** A route-matched guide with `auto-load` goes straight into the
  instructions, whole and in declared order, while it fits `guide_budget` (characters of
  `# Guide: <name>` plus its body; django-spec-agents' 8,000 by default). The rest of the
  offered guides are deferred capabilities the model loads by name.
- **By caller.** `guide_visible=(request, guide) -> bool` returning false withholds a guide
  from that caller, as a sync function like any view check. It is called once per guide per
  run, in a worker thread through `sync_to_async(thread_sensitive=True)`, so it may read
  permissions, a flag or any other row; it runs on headless runs (routines, fired tasks)
  too. A hidden guide's name never reaches the browser.

## Guides the thread loaded

A guide the model loaded through `load_capability` stays offered on the thread's later
runs, whatever route they come from: each run reads the loads from the history it runs on
(the messages the client sends, or a resumed run's server-held history), after its last
compaction, and passes those names to django-spec-agents as `kept`. A kept guide skips
the route check only: a tool it needs, `guide_visible` and the catalog still apply, and it
is never auto-loaded. A load the run refused (an unknown or unoffered guide) keeps nothing,
and an auto-loaded guide was never loaded by a call, so it still drops on a route change.

What "stays offered" carries depends on the history. The client's messages hold the
`load_capability` call and its result, never the guide's body, so on a client-history run
a kept guide is back in the catalog and the model loads it again if it needs it. A resumed
run's server-held history carries the loaded body, and keeping the guide registered keeps
that body instead of withdrawing it.

## Seeing what a run chose

Each run's selection is
[`GuideSelection`][django_spec_agents.guides.GuideSelection]: what loads, what is offered,
and each withheld guide with its reason (`not_visible`, `missing_tools` with the tools the
run lacks, or `route`). It is `AgentSession.guide_selection`, and with the
`django_ag_ui.agent` logger at `DEBUG` each run logs one line of names and reasons, never
a guide's text:

```text
guides for run r1: loaded=['week-first'] catalog=['tips'] withheld=['drag-help:missing_tools']
```

A guide withheld because an older web component did not declare its tool shows up there
as `missing_tools`.

## Where the text goes

Loaded guide text follows the operator instructions (`instructions=`, or what
`instructions_for_request` returns, which it never replaces) and precedes the fenced
client context, on every path: with the block in the instructions, with
`RUN_CONTEXT["DELIVERY"] = "tool"`, and with no block at all. A deferred guide's body,
once loaded, rides the model request too. Neither reaches the browser: no event carries a
guide's body, and a stored thread read back through `threads/` holds none, since the
conversation store keeps AG-UI messages, which have no instructions.

## The `ag_ui.guides_offered` event

A run that offers any guide sends one `ag_ui.guides_offered` CUSTOM event
(`GUIDES_OFFERED_EVENT_NAME`) right after `RUN_STARTED`, before any text. It names every
guide the run offers or loaded, kept guides included, in declared order, so a page can tell
a guide load from a skill load:

```json
{"type": "CUSTOM", "name": "ag_ui.guides_offered", "value": {"names": ["week-first", "tips"]}}
```

A withheld guide is never named, whether `guide_visible`, a missing tool or the route
withheld it, and no guide text rides the event. A run that offers none sends no event.

Like `ag_ui.connectors_need_connect`, the event is in the run's event log, so
`threads/<id>/events/` replays it on a reconnect to that run, live or finished while its
log is kept.

The names are also stored with the thread, for a page that rebuilds it after a reload.
With a conversation store, each save keeps one record of every guide the thread's runs
offered, and `GET threads/<id>/` returns their union, first seen first, beside the
messages. Neither those messages nor the snapshot a reconnect to `threads/<id>/events/`
opens with include the record:

```json
{"thread_id": "t1", "messages": [...], "guides_offered": ["agenda-tips", "week-first"]}
```

A thread whose runs offered none reads `[]`. The record carries names only, never a
withheld guide's name or guide text, and it survives a client that re-posts its own
activities. Only the server writes it: a record a client posts is dropped, and its names
are never believed.

## Names

Guide names share a namespace with skills, so:

- two guides of one name, or a guide named as a `SkillRegistry` skill or the bundled
  `create-skill`, raise `ImproperlyConfigured` when the server is built;
- with `skill_policy=`, a guide's name is reserved, so the skill editor and the authoring
  tools refuse to save a stored skill under it, and a stored skill that predates the guide
  is left out of each run with a logged warning (the guide wins), a `/name` pick of it
  included.

## Checking guides at startup

`server.check_guides()` runs django-spec-agents'
[`check_guides`][django_spec_agents.guides.check_guides] against what this mount can
offer: its host tools, `read_attachment` with an attachment store, `render_a2ui` with A2UI
on, and `guide_client_tools`. It returns Django `Error`s for a guide naming any other tool
(`django_spec_agents.E004`) and for an auto-load guide over `guide_budget`, which can never
load (`django_spec_agents.E006`). It builds no model, so a `manage.py` command without a
provider key runs it. It is not registered for you:

```python
from django.core import checks


@checks.register()
def agent_guides(app_configs, **kwargs):
    return server.check_guides()
```

An `agent_factory=` mount builds its own agent, but guides still ride each run's
capabilities and instructions.
