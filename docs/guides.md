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

## Where the text goes

Loaded guide text follows the operator instructions (`instructions=`, or what
`instructions_for_request` returns, which it never replaces) and precedes the fenced
client context, on every path: with the block in the instructions, with
`RUN_CONTEXT["DELIVERY"] = "tool"`, and with no block at all. A deferred guide's body,
once loaded, rides the model request too. Neither reaches the browser: no event carries a
guide's body, and a stored thread read back through `threads/` holds none, since the
conversation store keeps AG-UI messages, which have no instructions.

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
