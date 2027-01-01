# Mentions

A person types `@` and picks a colleague, or `#` and picks one of their conversations, and the
agent is told what they picked. **Your project says what each character finds**, and what the
agent is told of it: this package knows neither people nor conversations. They can also pick
[a named agent](#agents-under), which the run may then hand work to.

Hand `AGUIServer` one [`MentionSource`][django_ag_ui.MentionSource] per character:

```python title="urls.py"
from django_ag_ui import AGUIServer
from myproject.mentions import conversations, people

agent = AGUIServer(registry, csrf_exempt=False, mentions=[people, conversations])
```

With a source, the mount serves `mentions/` (route name `mentions`), which is what the web
component's `data-mentions-url` points at, names `mentions` in its
[capabilities document](agents-directory.md#capabilities-document), and fills `mentions_url` in
an [agents directory](agents-directory.md#agents). Without one there is no route and nothing
changes.

## People under `@`

```python title="myproject/mentions.py"
from django.contrib.auth import get_user_model
from django_ag_ui import MentionMatch, MentionSource


def _colleagues(request):
    """The people this caller may see: whoever shares a group with them."""
    shared = request.user.groups.all()
    return get_user_model().objects.filter(is_active=True, groups__in=shared).distinct()


def search_people(request, query):
    found = _colleagues(request).filter(username__icontains=query).order_by("username")
    return [
        MentionMatch(id=str(user.pk), kind="person", label=user.username, description=user.email)
        for user in found[:20]
    ]


def resolve_people(request, refs):
    ids = [ref.id for ref in refs if ref.id.isdecimal() and len(ref.id) < 19]
    found = _colleagues(request).filter(pk__in=ids)
    return {("person", str(user.pk)): f"{user.username}, {user.email}" for user in found}


people = MentionSource(
    name="people",
    trigger="@",
    label="People",
    kinds=("person",),
    search=search_people,
    resolve=resolve_people,
)
```

`search` and `resolve` read through the same `_colleagues`, so what a person is offered and what
the agent is told follow one rule. Both are plain functions that use the ORM: a sync callable runs
off the event loop.

## The user's own conversations under `#`

Both callables may be `async` instead. This source reads the mount's own conversation store, which
lists only the caller's threads:

```python title="myproject/mentions.py"
from django_ag_ui import MentionMatch, MentionSource
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore

store = DefaultConversationStore()


async def search_conversations(request, query):
    open_now = request.GET.get("thread")
    words = query.lower().split("-")
    rows = await store.list(request=request)
    return [
        MentionMatch(id=row.thread_id, kind="conversation", label=row.title)
        for row in rows
        if row.thread_id != open_now and all(word in row.title.lower() for word in words)
    ]


async def resolve_conversations(request, refs):
    rows = await store.list(request=request)
    return {("conversation", row.thread_id): row.title for row in rows}


conversations = MentionSource(
    name="conversations",
    trigger="#",
    label="Conversations",
    kinds=("conversation",),
    search=search_conversations,
    resolve=resolve_conversations,
)
```

**A space ends the search**, under every character, so `# Heading` opens nothing. A `-` can stand
between words instead: this source finds the titles that hold every word, in any order, so
`#plan-q3` finds "Q3 budget plan". The composer passes the `-` on as typed, so it is the function
above that splits on it, and a source of your own has to do the same to take several words.

**The conversation the person is in is left out**, by [the `thread` key](#the-thread-key) of the
search. The id is only compared with the ids of the caller's own rows, so one that is missing,
unknown or malformed leaves out nothing.

**A conversation resolves to its title, not to what was said in it.** The agent learns which
conversation the person means, with its id. To read it, the agent needs a tool, and that is yours
to give: a [`@tool`][django_ag_ui.tool] that takes the thread id, loads the conversation through
the store as the acting user, and returns as much of it as you want the model to pay for.

## Agents under `@` { #agents-under }

A named agent is a row of your django-spec-agents `AbstractNamedAgent` model: it has a handle, an
identity of its own and a sponsor. [`agent_mention_source`][django_ag_ui.agent_mention_source]
finds them through the model's own `agent_policy()`:

```python title="myproject/agent_mentions.py"
from django_ag_ui import agent_mention_source
from myproject.models import TeamAgent

agents = agent_mention_source(TeamAgent)
```

An agent is offered, and resolves, when `visible(request)` returns it, it is enabled, and
`can_mention(request, agent)` allows it. Anything else reads as not found, whichever it was.
`can_mention` is a plain `def`: an `async def` counts as a no, so nobody is offered.

**The menu shows the agent's name and its description**: `shown_name()`, which is the handle for an
agent without a name, and `description`. The match's id stays the handle. A search finds an agent by
either: `@7f3a` and `@weekly-report` both find "Weekly report" with the handle `weekly-report-7f3a`,
since a `-` stands between the words of a name. Agents are listed by name. Where two names read the
same, the handle stands beside each, "Weekly report (weekly-report-7f3a)", in the menu and in the
message.

**The model is told the name too**, as a quotation with the handle beside it, because a person wrote
the name and `delegate_to` takes the handle:

```text
- @Weekly report (kind: agent, id: weekly-report-7f3a): a named agent, which works on its own: 'Weekly report' (handle 'weekly-report-7f3a')
```

The name is read again on each run, so a renamed agent is told by its present name. The description
is for the menu and is not told.

**The task and its report carry the name too**, where it says more than the handle. The receipt that
`delegate_to` answers has `handle` and `shown_name`, and the report's `task` metadata has `agentHandle` and
`shownName` beside `agentName`, which stays the id of the mount that ran it. An agent without a name of its own
has neither `shown_name` nor those two keys. See [the metadata of a report](detached-runs.md#a-message-no-user-wrote-says-where-it-came-from).

**A mentioned agent is one the run may ask.** The handles that resolved become
`ctx.deps.mentioned_agents`, and django-spec-agents' `DelegationToolset` offers its tool
`delegate_to` for those handles only; a run that mentions no agent is not offered it. Give the
mount the toolset, and the work item model whose runs the agents do:

```python title="urls.py"
from django_ag_ui import AGUIServer
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.work_items.delegation_toolset import DelegationToolset
from myproject.agent_mentions import agents
from myproject.models import TeamWork

agent = AGUIServer(
    registry,
    id="helper",
    csrf_exempt=False,
    conversation_store=DefaultConversationStore(),
    run_store=DefaultRunStore(),
    step_store=DefaultStepStore,
    inbound_queue=DefaultInboundQueue(),
    mentions=[agents],
    toolsets=[DelegationToolset("helper", work_items=TeamWork)],
    work_items=TeamWork,
)
```

The message still goes to this mount's agent, which decides whether to hand the work on. The work
runs in a thread of its own, as the named agent on behalf of the person, and reports back here:
see [Work a named agent does](detached-runs.md#work-a-named-agent-does).

The agents are asked for **before the run begins**, on both [channels](#the-two-channels), because
the tools a run is offered depend on them. The run timeout reaches that lookup; a cancel takes
effect once it returns.

### Order and search

With many agents, pass `find=` to say which ones a search finds, and in what order. This one also
reads the description, and lists the caller's own agents first:

```python title="myproject/own_agents_first.py"
from django_ag_ui import agent_mention_source
from myproject.models import TeamAgent


def own_first(request, query, agents):
    def holds(agent):
        text = f"{agent.shown_name()} {agent.handle} {agent.description}".casefold()
        return all(word in text for word in query.casefold().split("-"))

    found = [agent for agent in agents if holds(agent)]
    return sorted(found, key=lambda agent: agent.sponsor_id != request.user.pk)


agents = agent_mention_source(TeamAgent, find=own_first)
```

- `agents` is what `visible(request)` returned, without the disabled ones, in the order of their names.
  The rows are loaded already, so reading their own fields costs no query.
- **The policy still decides who is listed.** An agent `find` answers that is not among `agents` is
  left out, and `can_mention` is asked about each one it answers, best first, until the menu's 50 are
  found.
- An empty `query` asks for suggestions.
- `find` is sync and may use the ORM. An `async def` raises `ImproperlyConfigured` at startup.

Each search loads every agent `visible` returns, in one query when that is one queryset. An override
of `shown_name()` that reads a related row, such as the company, costs a query per agent unless
`visible` selects it with `select_related`.

### People and agents under one `@`

Two sources cannot share a trigger, so one source answers for both. Start from the agents' and
replace what it searches and resolves; it has to stay an
[`AgentMentionSource`][django_ag_ui.AgentMentionSource], since what a plain `MentionSource`
resolves is only ever a text:

```python title="myproject/agent_mentions.py"
from dataclasses import replace

from myproject.mentions import resolve_people, search_people


def search_everyone(request, query):
    return [*agents.search(request, query), *search_people(request, query)]


def resolve_everyone(request, refs):
    return {**agents.resolve(request, refs), **resolve_people(request, refs)}


everyone = replace(
    agents,
    name="everyone",
    label="People and agents",
    kinds=("agent", "person"),
    search=search_everyone,
    resolve=resolve_everyone,
)
```

Pass `mentions=[everyone]` in place of the two.

## A source

| Field | Meaning |
| --- | --- |
| `name` | The word a search names the source by. |
| `trigger` | The one character that opens the menu: not a letter, a digit, whitespace or `/`, which opens skills. |
| `label` | What the menu calls it. |
| `kinds` | The kinds of thing it answers. One source may answer several (people and teams under `@`). |
| `search(request, query)` | The matches, best first, **already limited to what this user may see**. An empty `query` asks for suggestions. `request.GET` may name [the open conversation](#the-thread-key). |
| `resolve(request, refs)` | A short text by `(kind, id)`. Leave a key out when the thing does not exist or the user may not see it. |

A wrong list raises `ImproperlyConfigured` at startup: a trigger the table forbids, an empty
`name`, no `kinds`, or two sources that share a trigger, a name or a kind. A reference names only
its kind, so two sources with one kind could not be told apart. Mentions also need
[`RUN_CONTEXT["MAX_CHARS"]`](configuration.md#run_context) above 0, because at 0 the agent would
never be told of them.

## The route

`mentions/` answers `GET` only and has the mount's own policy (`require_authenticated`,
`get_user`, `authorize`), as `tools/` does. `search` gets the request that policy admitted.

| Request | Answer |
| --- | --- |
| `GET mentions/` | The triggers: `[{"name": "people", "trigger": "@", "label": "People"}, ...]` |
| `GET mentions/?trigger=people&q=an`, and `&thread=<id>` with a conversation open | The matches: `[{"id": "42", "kind": "person", "label": "ana", "description": "..."}]`, or `404` for a name no source has |

- `trigger` is the source's `name`, never its character.
- <span id="the-thread-key"></span>`thread` is the id of the conversation the person is in, the
  `threadId` its runs carry. `@artooi/agents-web-components` sends it from 0.59.0 on, under every
  trigger, and a source reads it as `request.GET.get("thread")`. It is **optional**: an older
  component never sends it, and a newer one leaves it out while it knows that nothing has been sent
  in the conversation. It **may name a conversation the server does not know**, such as a new one
  in a chat whose own `conversationStore` has no `isUnsent`. It is a **claim from the browser**:
  use it to leave a row out, never to grant anything, offer anything or say whether a conversation
  exists.
- At most 50 matches are sent. A `q` longer than 200 characters matches nothing and is not searched.
- A match whose kind the source does not declare is left out and logged, since a run could not
  resolve it.
- A composer searches while the person types. `mentions_throttle=` takes the same `Throttle` as
  [`throttle=`](configuration.md#mentions_throttle) and limits the searches; the list of triggers
  is not counted.

## What the agent is told

The composer sends what was picked on the user message, as `metadata.mentions`. A run collects the
references of the whole conversation, newest message first and each thing once, and resolves at
most 20. On a resume or a fork that includes the stored turns the client did not post again. Each
source is asked **once per run**, inside the run, with the run's own request, unless its
[`resolve` raises](#a-resolve-that-raises). A cancel and the run timeout reach an `async` `resolve`
that is still waiting, and end the run. A `resolve` that is `sync` and blocks cannot be
interrupted: give a lookup its own timeout. On a queued or headless run the request carries the
run's user and no session.

The answers go inside the [fenced client context](configuration.md#run_context), one line each:

```text
description: What the user mentioned in this conversation
value:
- @ana (kind: person, id: 42): ana, ana@example.com
- not found or not permitted: @bob
```

- **An id from the browser is a claim.** Each run resolves every reference again, so access that
  was taken away after the first turn is refused in the next. The search having offered it proves
  nothing. An id may be any string, so check its shape and length before a query that would
  raise on it: a 30-digit id is a `pk` no integer column holds.
- **There is one refusal.** A thing that does not exist, one the user may not see and a kind no
  source answers read the same, so the agent cannot reveal which it was. The verdict leads the
  line, so a block cut short never shows the browser's words without it.
- <span id="a-resolve-that-raises"></span>**A `resolve` that raises does not fail the run.** When
  a call with several references raises, each is asked for again on its own, so one malformed id
  does not refuse the others. A reference that raises alone reads as refused, in the same words as
  any other. A source that is down therefore costs at most 20 more calls in a run, each with
  whatever timeout your lookup has. The error of the first call is logged once on the
  `django_ag_ui.mentions` logger; those of the calls that follow are not. A cancelled run asks for
  nothing more.
- **Resolved text is data other people wrote.** It is never placed beside your instructions, its
  whitespace is collapsed so that it stays on its own line, and it cannot close the fence. The
  same holds for the text the browser sent.
- **Keep it short.** 500 characters of each text are used. Mentions share `MAX_CHARS` with the
  rest of the client context and come first, so a long page map is cut before they are.
- A malformed reference is skipped.

`RUN_CONTEXT`'s `CLIENT_CONTEXT` and `ATTACHMENT_MANIFEST` do not turn mentions off: passing a
source is what turns them on.

### The two channels

[`RUN_CONTEXT["DELIVERY"]`](configuration.md#delivery-two-defensible-answers) says how the block
travels, and mentions work on both.

- `"instructions"` (the default): the block is part of the run's instructions. It is there on every
  model request, and it is neither stored in the thread nor sent to the browser, so **each run is
  told only what resolves now**. The sources are asked when the run's first model request is built.
- `"tool"`: the block is what the `get_client_context` tool returns. The model has to call it,
  and on a mount with sources the tool says it holds what the user mentioned. **`resolve` is asked
  only when the model calls the tool**, once, even if it calls it twice in one response; a run that
  never calls it asks no source but the [agents'](#agents-under). The result is streamed to the browser and stored in the thread like any tool's. A later run still
  reads that stored result, so **the text of a mention resolved in an earlier turn stays in the
  conversation after access is taken away**, although the new block refuses it. Choose
  `"instructions"` when that matters.
