# Recipes for a host project

Four things a project often needs, each done with what `AGUIServer` and Pydantic AI already
offer, and what each one does not cover. The test suite runs every example on this page.

## Give each group its own tools

An entry of `toolsets=` may be a function. It takes the run's context and returns the toolset to
offer, or `None` for none:

```python title="myproject/group_tools.py"
from django_ag_ui import AGUIServer
from django_spec_agents.agent.types.agent_deps import AgentDeps
from pydantic_ai import FunctionToolset, RunContext

from myproject.agent_tools import registry

public = FunctionToolset()
staff = FunctionToolset()


@public.tool_plain
def opening_hours() -> str:
    """When the shop is open."""
    return "9 to 17"


@staff.tool_plain
def refund_order(number: int) -> str:
    """Refund an order."""
    return f"Order {number} is refunded."


def tools_for_user(ctx: RunContext[AgentDeps]) -> FunctionToolset[AgentDeps]:
    user = ctx.deps.user
    return staff if user is not None and user.is_staff else public


server = AGUIServer(registry, toolsets=[tools_for_user])
```

The tools of `registry` are offered to everyone, beside the ones the function returns.
`ctx.deps.user` is `None` in a run that
[no person asked for](detached-runs.md#work-a-named-agent-does), so the function allows for it.

It is called before each request to the model, on the event loop. A query there has to be
an async one: a sync query ends the run with `RUN_ERROR`.

```python title="myproject/support_tools.py"
from django_ag_ui import AGUIServer
from django_spec_agents.agent.types.agent_deps import AgentDeps
from pydantic_ai import FunctionToolset, RunContext

from myproject.agent_tools import registry
from myproject.group_tools import public, staff


async def tools_for_group(ctx: RunContext[AgentDeps]) -> FunctionToolset[AgentDeps]:
    user = ctx.deps.user
    if user is not None and await user.groups.filter(name="support").aexists():
        return staff
    return public


server = AGUIServer(registry, toolsets=[tools_for_group])
```

What it does not cover:

- **`tools/` does not list what such a function returns**, for any caller. A page that reads its
  card labels from `tools/` finds none for these tools.
- **A filter does not shorten `tools/`.** Pydantic AI's `PrepareTools` capability takes a tool away
  from the model, but `tools/` goes on listing the name. Do not count on a filter to keep the name of a
  `registry` tool from a caller. A tool that only such a function returns is not listed at all.
- **Nothing checks the names at startup.** If a function returns a tool named like one of
  `registry`, the server is built without an error, and then every run that is offered both ends with
  `RUN_ERROR`. Only the people in that group see it, so test one run for each group.

Stores need no function of this kind. A conversation, run or attachment store is handed the request
with each call, so a store can already decide by `request.user`.

## Tell runs apart

`deps_factory=` builds what tools see as `ctx.deps`, from the request. In a browser's run,
`request.resolver_match.url_name` is the route it was posted to. A run started on the server has no
route, so `headless_request` marks its request:

```python title="myproject/run_kind.py"
from dataclasses import dataclass

from django_ag_ui import AGUIServer
from django_spec_agents.agent.types.agent_deps import AgentDeps


@dataclass
class HostDeps(AgentDeps):
    run_kind: str = ""


class HostServer(AGUIServer):
    def headless_request(self, principal):
        request = super().headless_request(principal)
        request.run_kind = "headless"
        return request


def build_deps(request):
    kind = getattr(request, "run_kind", None) or request.resolver_match.url_name
    return HostDeps(
        user=request.user,
        ip_address=request.META.get("REMOTE_ADDR"),
        call_context={"request": request},
        run_kind=kind,
    )
```

Pass it as `HostServer(registry, deps_factory=build_deps)`. A tool then reads `ctx.deps.run_kind`:

| `run_kind` | The run |
| --- | --- |
| `endpoint` | a browser posted it to the mount |
| `resume` | a browser resumed a run |
| `fork` | a browser branched off a run |
| `headless` | the server started it, or a worker took it from a queue |

A [saved widget](widgets.md)'s own endpoints build the deps too, with no run. There it is the name of their
route, such as `widget_refresh`, so compare it with the names you mean.

To refuse a run by its kind, use [`before_run=`](configuration.md#before_run), where
`request.resolver_match.url_name` is `endpoint`, `resume` or `fork`.

What it does not cover:

- **A person's queued run reads `headless`.** With `firing_queue=`, a detached browser run is
  [run by a worker](queued-runs.md#a-detached-browser-start), which gets `headless_request` and not the
  browser's request. Nothing on that request tells the run from one of a routine. So `headless` means that
  the run has no browser request, never that no person asked for it: do not grant or refuse anything by it.
- **`resolver_match` is set by Django's URL routing.** It is `None` on a request that a test builds with
  `RequestFactory` and hands to a view, so test through Django's test client.

## Hear that a run ended

For the runs of signed-in people, extend the run store. `finish` is called as each run ends, with how
it ended:

```python title="myproject/run_store.py"
import logging

from django_spec_agents.contrib.store.default_run_store import DefaultRunStore

logger = logging.getLogger("myproject.runs")


class NotifyingRunStore(DefaultRunStore):
    async def finish(self, thread_id, run_id, outcome, *, request, waiting=()):
        recorded = await super().finish(
            thread_id, run_id, outcome, request=request, waiting=waiting
        )
        if recorded:
            logger.info("run %s of user %s: %s", run_id, request.user.pk, outcome)
        return recorded
```

Pass it as `run_store=NotifyingRunStore()`. `outcome` is `completed`, `waiting` (the run stopped to ask a
person), `cancelled`, `timed_out` or `error`. `finish` answers `False` when the run no longer held its
thread, and then another run's state stands.

A run of an anonymous caller has no run store. To hear of those as well, wrap the run in a capability:

```python title="myproject/run_end.py"
import logging

from pydantic_ai import DeferredToolRequests
from pydantic_ai.capabilities import AbstractCapability

logger = logging.getLogger("myproject.runs")


class LogRunEnd(AbstractCapability):
    async def wrap_run(self, ctx, *, handler):
        ended = "cut off"
        try:
            result = await handler()
            waits = isinstance(result.output, DeferredToolRequests)
            ended = "waiting" if waits else "completed"
            return result
        except Exception:
            ended = "error"
            raise
        finally:
            logger.info("run %s: %s", ctx.run_id, ended)
```

Pass it as `capabilities=[LogRunEnd()]`. The two differ:

| | `finish` | `wrap_run` |
| --- | --- | --- |
| An anonymous caller's run | not called | called |
| A cancelled run and a timed out one | `cancelled` and `timed_out` | both raise `CancelledError` |
| The stored thread | already has the run's answer | does not have it yet |
| An exception of your own code | is logged, and the run is as it was | ends the run with `RUN_ERROR` |

**Neither is called when the process dies**, killed or out of memory, so do not make it the
only place that gives something back. With a run store, the thread of such a run reads `failed` with the reason
`interrupted` once its lease lapses ([Thread status](detached-runs.md#thread-status)). Nothing is called then
either: it shows when the thread is next read.

## Test without a model

To test the server your project mounts, and not a second one built for the test, give it a
`WrapperModel` around the real model:

```python title="myproject/agent.py"
from django_ag_ui import AGUIServer
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from pydantic_ai.models.wrapper import WrapperModel

from myproject.agent_tools import registry

model = WrapperModel("anthropic:claude-sonnet-5-6")
server = AGUIServer(registry, model=model, conversation_store=DefaultConversationStore())
```

A test then puts a `TestModel` in the place of its `wrapped`. With pytest-django and an async test runner,
and the server mounted with `path("agent/", server.urls)`:

```python title="tests/test_agent.py"
import json

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.http import HttpRequest
from django.urls import reverse
from django_ag_ui import Conversation
from pydantic_ai.models.test import TestModel

from myproject.agent import model, server


def sign_in(client):
    user = User.objects.create_user("ana")
    client.force_login(user)
    return user


def run_input(text):
    return {
        "threadId": "t1",
        "runId": "r1",
        "messages": [{"id": "u1", "role": "user", "content": text}],
        "state": {},
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }


@pytest.mark.django_db(transaction=True)
async def test_the_agent_answers(async_client, monkeypatch):
    fake = TestModel(call_tools=[], custom_output_text="It ships today.")
    monkeypatch.setattr(model, "wrapped", fake)
    await sync_to_async(sign_in)(async_client)

    response = await async_client.post(
        reverse("ag_ui:endpoint"), run_input("Where is order 7?"), content_type="application/json"
    )
    stream = b"".join([chunk async for chunk in response]).decode()
    lines = [line for line in stream.splitlines() if line.startswith("data: ")]
    events = [json.loads(line.removeprefix("data: ")) for line in lines]
    text = [event["delta"] for event in events if event["type"] == "TEXT_MESSAGE_CONTENT"]

    assert "".join(text) == "It ships today."
    assert events[-1]["type"] == "RUN_FINISHED"


@pytest.mark.django_db(transaction=True)
async def test_a_stored_thread_is_served(async_client):
    request = HttpRequest()
    request.user = await sync_to_async(sign_in)(async_client)
    messages = [
        {"id": "u1", "role": "user", "content": "Where is order 7?"},
        {"id": "a1", "role": "assistant", "content": "It ships today."},
    ]
    await server.conversation_store.save(Conversation("t1", messages), request=request)

    response = await async_client.get(reverse("ag_ui:thread", args=["t1"]))

    assert [m["content"] for m in response.json()["messages"]] == [
        "Where is order 7?",
        "It ships today.",
    ]
```

- **A `TestModel` calls every tool it is offered** unless you pass `call_tools=[]` or a list of names, and
  the tools really run.
- **`WrapperModel` builds the real model at import**, so the provider's key has to be set in the tests too. Any
  text will do: the test sends it nowhere.
- **Make stored messages by saving a `Conversation`**, as above, not by creating rows of the store's models.
  A stored message carries a digest that django-spec-agents computes itself, with a function that is not public.
  The messages are AG-UI's, in the form a client posts them.
- **A plain post does not read the stored messages to the model.** A browser posts the thread it shows, and
  that is what the model gets. A [headless run](detached-runs.md#start-a-headless-run) on the thread is given
  the stored messages, so test what the model reads of them there.
