# Named agents

A **named agent** is an agent people know by name, such as "Weekly report". It is a row of your
django-spec-agents `AbstractNamedAgent` model: it has a handle, instructions of its own, limits, and a
sponsor, the person who answers for it. Its
[guide](https://artui.github.io/django-spec-agents/named-agents/) says what one is and how it runs.

Hand the model to [`AGUIServer`][django_ag_ui.AGUIServer] and the mount serves `named-agents/`: a list of
the agents a person may see, and, if you turn the editor on, the routes that create and edit them.

!!! info "The contract"
    The wire shape is the web component's [named agents contract](https://artui.github.io/agents-web-components/contract/named-agents/):
    every route, key and refusal is there. This page covers what django-ag-ui adds and what it asks of your
    policy. No element of the web component reads the surface yet.

## The smallest setup

The model and the policy are yours. Here everyone signed in sees every agent, and staff create and edit
them:

```python title="myproject/models.py"
from django.conf import settings
from django.db import models
from django_spec_agents.contrib.agent_users.agent_user_resolver import AgentUserResolver
from django_spec_agents.contrib.agent_users.create_agent_user import create_agent_user
from django_spec_agents.named_agents import AbstractNamedAgent


class NamedAgent(AbstractNamedAgent):
    sponsor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    @classmethod
    def agent_policy(cls):
        return NamedAgents()

    @classmethod
    def identity_resolver(cls):
        return AgentUserResolver()


class NamedAgents:
    def visible(self, request):
        return NamedAgent.objects.select_related("sponsor").order_by("name", "pk")

    def can_mention(self, request, agent):
        return True

    def can_delegate(self, chain, agent):
        return True

    def can_write(self, request, agent):
        return request.user.is_staff

    def sponsor_valid(self, agent):
        return agent.sponsor.is_staff

    def new_agent(self, request):
        return NamedAgent(sponsor=request.user) if request.user.is_staff else None

    def provision(self, request, agent):
        agent.identity_key = create_agent_user(agent.handle).user.username
```

```python title="urls.py"
from django.urls import path
from django_ag_ui import AGUIServer
from myproject.models import NamedAgent

agent = AGUIServer(
    registry,
    id="helper",
    csrf_exempt=False,
    named_agents=NamedAgent,
    named_agent_editor=True,
)

urlpatterns = [path("agent/", agent.urls)]
```

The list is at `/agent/named-agents/` (`reverse("ag_ui:named_agents")`), and each agent is written at
`/agent/named-agents/<id>/` (`named_agent`). `AgentUserResolver` needs
`django_spec_agents.contrib.agent_users` in `INSTALLED_APPS`. Named agents need the `[specs]` extra.

**Without `named_agent_editor=True` the list is read only**: it is the one route, and it offers no edit to
anyone, whatever your policy says.

**The mount's `id` is part of the list.** It holds the agents whose `agent_id` is that `id`, and a new agent
gets it. So two mounts over one model each list their own, and an agent of another mount is a `404`. An
[agents directory](agents-directory.md) gives each mount's address as `named_agents_url`.

`AGUIServer` raises `ImproperlyConfigured` when it has no `id`, when the model returns no
`agent_policy()`, when `work_items=` or `routine_model=` names another model in `named_agent_model()`, and when
the model leaves out `name`, `description` or `instructions`: an editor could not save all three texts.

## Who may do what

| To | Your policy's method |
| --- | --- |
| see an agent, its instructions, its sponsor's name, its tools and why it is paused | `visible` |
| have it work for them | `can_mention` |
| change its texts, turn it on and off, and read its limits | `can_write` |
| create one | `new_agent`, and `can_write` of what it returns |
| set what it may spend and the tools it uses on its own | `can_write` and `can_set_limits` |
| answer for it | `sponsor_valid`, asked with them as its `sponsor` |

- **Everyone who sees an agent sees its instructions**, since it could repeat them to anyone who asks. Only
  its limits are kept to those who may write it.
- **Everyone who sees a paused agent reads why.** django-spec-agents may quote a limit in a reason it writes, so
  those who may not write the agent get only its first words, such as "Its own work was stopped." A reason that
  your code puts in `paused_reason` is shown as it is. One that django-spec-agents writes when the sponsor left never holds their
  name: the row has the sponsor beside it, worded as [below](#who-answers-for-an-agent).
- **An agent someone sees and may not write is a `403`** on a write, and one they do not see a `404`.
- **Let whoever may create an agent write it too.** A client expects to edit what it just made.
- Each write goes through django-spec-agents' own function, which asks your policy again about the locked row
  and calls your `after_write`, if you have one.
- **Write every method as a plain `def`.** An `async def` is never awaited, and its answer counts as a no.

`canMention` is true where a run finds the agent that this person mentions: the mount has an
[`agent_mention_source`](mentions.md#agents-under), or another `AgentMentionSource`, among its `mentions=`, your
policy's `can_mention` agrees, and that source finds the agent for this person. For an agent that is off,
which no source finds, `can_mention` decides. The list does not check two things that the agent also needs to
get the work: the mount's `DelegationToolset`, and your policy's `can_delegate`. If `can_delegate` may refuse
someone, have `can_mention` refuse them too.

## What your policy may add

The policy works without these. Each is a method you may leave out.

| Method | Without it |
| --- | --- |
| `new_agent(request)` | nobody creates an agent here |
| `can_set_limits(request, agent)` | nobody sets limits here |
| `sponsor_name(request, agent)` | the sponsor is shown by full name, else by user name |
| `row_extras(request, agent)` | a row holds the contract's keys only |

`provision`, `after_write` and `scanner` work here too: see
[what your policy adds](https://artui.github.io/django-spec-agents/named-agents/#what-your-policy-adds).
**The list calls `new_agent` to learn whether to offer New**, so it must not save anything.

### Who answers for an agent

Everyone who sees an agent reads its sponsor's name: `get_full_name()`, and where that is empty the **user
name**. If people sign in by email, that is an email address, shown to everyone who sees the agent. Add
`sponsor_name` to say something else:

```python
class NamedAgents:
    ...

    def sponsor_name(self, request, agent):
        return agent.sponsor.get_full_name() or "A colleague"
```

It is asked only about an agent that has a sponsor. An empty answer or `None` shows no sponsor, and never
falls back to the user name.

**When the sponsor left**, turning the agent on is a `409` with the code `needs_sponsor`. The same request
with `"answerForIt": true` makes the caller its sponsor, if `sponsor_valid` agrees. A sponsor who may still
answer is never replaced.

### Limits

`can_set_limits` opens three things: an amount for each run, an amount for each UTC day, and the tools the agent may
use in work that no person asked for, such as a [routine](routines.md#a-routine-that-runs-as-a-named-agent) of
its own. A new agent has no such tool.

- **An amount needs `spend_store()` on the model**, which counts what the agent spends. Without one an amount
  is refused with a `400`, because every run of an agent with a limit that nothing counts is refused.
- The tools to choose from are the mount's server tools, the same list
  [a routine may be granted](routines.md#what-can-be-granted). A tool the agent already has may stay after the
  mount lost it.

### Keys of your own

`row_extras` adds keys to an agent's row, for a page of yours to show, such as its team:

```python
class NamedAgents:
    ...

    def row_extras(self, request, agent):
        return {"acme_team": agent.team.name}
```

Put an underscore in each key: the contract never does, so a later version cannot take yours. A key without
one raises `ImproperlyConfigured`. **Everyone who sees the agent gets the keys**, so add nothing that they may
not read. `None` or an empty mapping adds none.

## A name of your own wording

An agent is listed by its `name` as it is stored, so that an editor edits that. Where your model's
`shown_name()` says something else, such as `Weekly report (Acme)`, the row has it as `shownName`, for the page
to show.

## Keep the list cheap

The list costs the query of your `visible`, one more for the sponsors unless you select them, and, with an
agent mention source, one more `visible`. It does not grow with the number of agents, as long as your own methods
do not query. They are asked about each agent, so **select in `visible` every related row that they read**:

```python
class NamedAgents:
    ...

    def visible(self, request):
        return NamedAgent.objects.select_related("sponsor", "team").filter(
            team__members=request.user
        )
```

These are `can_write`, `can_set_limits`, `can_mention`, `sponsor_name` and `row_extras`, and the model's
`shown_name()`. `sponsor_valid` is not asked for the list. Do not `defer()` the fields of the agent: the list
sends nearly all of them.

See [`NamedAgentEditorView`][django_ag_ui.named_agents.named_agent_editor_view.NamedAgentEditorView] in the API reference.
