from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import AnonymousUser, Group, User
from django.urls import path
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from pydantic_ai.capabilities import AbstractCapability, PrepareTools
from pydantic_ai.exceptions import UserError
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer, ToolRegistry, tool
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_events_view import _drain, _events, _route, _started
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.widgetapp import people as widgets

pytestmark = pytest.mark.django_db(transaction=True)

_PAGE = (Path(__file__).parents[1] / "docs/recipes.md").read_text()
_BLOCKS = dict(re.findall(r'^```python title="([^"]+)"\n(.*?)^```', _PAGE, re.S | re.M))


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    @tool(registry)
    def look_up() -> str:
        """Look something up."""
        return "found"

    return registry


@pytest.fixture
def recipe(monkeypatch: pytest.MonkeyPatch, settings: Any) -> Any:
    """Imports a file of the page as a project that copied it would."""
    settings.DJANGO_AG_UI = {"MODEL": "test", "TOOL_FAILURE": {"INCLUDE_DETAIL": True}}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused")
    registry = _registry()

    def load(name: str) -> ModuleType:
        dotted = name.removesuffix(".py").replace("/", ".")
        module = ModuleType(dotted)
        monkeypatch.setitem(sys.modules, dotted, module)
        code = compile(_BLOCKS[name], name, "exec", dont_inherit=True)
        exec(code, vars(module))  # noqa: S102 - the documented code is what is under test
        return module

    monkeypatch.setitem(sys.modules, "myproject", ModuleType("myproject"))
    tools = ModuleType("myproject.agent_tools")
    vars(tools)["registry"] = registry
    monkeypatch.setitem(sys.modules, tools.__name__, tools)
    return load


def _request(user: Any = None, *, run: str = "r1", detach: bool = False) -> Any:
    body = {
        "threadId": "t1",
        "runId": run,
        "state": {},
        "messages": [{"id": f"u-{run}", "role": "user", "content": "hi"}],
        "tools": [],
        "context": [],
        "forwardedProps": {"detach": detach},
    }
    request = AuthedAsyncRequestFactory().post("/agent/", body, content_type="application/json")
    if user is not None:
        request.user = user
    return request


async def _run(server: AGUIServer, user: Any = None) -> list[dict[str, Any]]:
    return _events(await _drain(await _route(server, "endpoint")(_request(user))))


async def _called(server: AGUIServer, user: Any) -> set[str]:
    """The tools a run calls: all it is offered, as a ``TestModel`` does."""
    events = await _run(server, user)
    assert events[-1]["type"] == "RUN_FINISHED", events[-1]
    return {event["toolCallName"] for event in events if event["type"] == "TOOL_CALL_START"}


def _listed(server: AGUIServer, user: Any) -> list[str]:
    request = AuthedAsyncRequestFactory().get("/agent/tools/")
    request.user = user
    return [entry["name"] for entry in json.loads(_route(server, "tools")(request).content)]


# The context of a run no person asked for.
_NOBODY = SimpleNamespace(deps=AgentDeps(user=None))


async def _people() -> tuple[User, User]:
    create = sync_to_async(User.objects.create_user)
    return await create("ana", is_staff=True), await create("bob")


def test_every_example_is_one_these_tests_run() -> None:
    assert _PAGE.count("```python") == len(_BLOCKS) == 7
    assert all(f'recipe("{name}")' in Path(__file__).read_text() for name in _BLOCKS)


async def test_each_group_is_offered_its_own_tools_and_the_catalog_lists_neither(
    recipe: Any,
) -> None:
    ana, bob = await _people()
    page = recipe("myproject/group_tools.py")

    assert await _called(page.server, ana) == {"look_up", "refund_order"}
    assert await _called(page.server, bob) == {"look_up", "opening_hours"}
    assert [_listed(page.server, user) for user in (ana, bob)] == [["look_up"], ["look_up"]]
    assert page.tools_for_user(_NOBODY) is page.public


async def test_a_function_may_ask_the_database_only_with_an_async_query(recipe: Any) -> None:
    ana, bob = await _people()
    await sync_to_async(bob.groups.add)(await Group.objects.acreate(name="support"))
    page = recipe("myproject/group_tools.py")
    asks = recipe("myproject/support_tools.py")

    def with_a_sync_query(ctx: Any) -> Any:
        return page.staff if ctx.deps.user.groups.exists() else page.public

    refused = await _run(AGUIServer(_registry(), toolsets=[with_a_sync_query]), bob)

    assert await _called(asks.server, ana) == {"look_up", "opening_hours"}
    assert await _called(asks.server, bob) == {"look_up", "refund_order"}
    assert await asks.tools_for_group(_NOBODY) is page.public
    assert refused[-1]["type"] == "RUN_ERROR"
    assert "from an async context" in refused[-1]["message"]


async def test_the_function_is_called_before_each_request_to_the_model(recipe: Any) -> None:
    ana, _ = await _people()
    page = recipe("myproject/group_tools.py")
    asked: list[str] = []

    def counted(ctx: Any) -> Any:
        asked.append(ctx.deps.user.username)
        return page.tools_for_user(ctx)

    await _called(AGUIServer(_registry(), toolsets=[counted]), ana)

    assert asked == ["ana", "ana"]


async def test_a_filter_takes_a_tool_from_the_model_and_not_from_the_catalog(recipe: Any) -> None:
    recipe("myproject/group_tools.py")
    ana, _ = await _people()
    nothing = PrepareTools(lambda ctx, tools: [])
    server = AGUIServer(_registry(), capabilities=[nothing])

    assert await _called(server, ana) == set()
    assert _listed(server, ana) == ["look_up"]


async def test_a_name_that_is_taken_fails_only_the_runs_offered_both(recipe: Any) -> None:
    ana, bob = await _people()
    page = recipe("myproject/group_tools.py")
    page.staff.add_function(lambda: "taken", name="look_up")

    refused = (await _run(page.server, ana))[-1]

    assert refused["type"] == "RUN_ERROR"
    assert "conflicts with existing tool from the agent: 'look_up'" in refused["message"]
    assert await _called(page.server, bob) == {"look_up", "opening_hours"}


@pytest.fixture
def mounted(settings: Any) -> Any:
    """Serves a server at ``agent/`` to Django's test client, which can log a person in."""
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
    settings.MIDDLEWARE = [
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
    ]

    def mount(server: AGUIServer) -> None:
        urls = ModuleType("mounted_urls")
        vars(urls)["urlpatterns"] = [path("agent/", server.urls)]
        settings.ROOT_URLCONF = urls

    return mount


def _host(page: ModuleType, queue: Any = None) -> tuple[Any, list[str]]:
    """The page's server with what each kind of run needs, and the kind each of its runs read."""
    kinds: list[str] = []

    def note_the_kind(ctx: Any) -> None:
        kinds.append(ctx.deps.run_kind)

    server = page.HostServer(
        ToolRegistry(),
        toolsets=[note_the_kind],
        id="host",
        model=TestModel(),
        deps_factory=page.build_deps,
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=60),
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        step_store=DefaultStepStore,
        firing_queue=queue,
    )
    return server, kinds


async def _post(
    client: Any, url: str, run: str, *, thread: str = "t1", detach: bool = False
) -> Any:
    body = json.loads(_request(run=run, detach=detach).body)
    return await client.post(url, {**body, "threadId": thread}, content_type="application/json")


async def test_a_run_is_told_apart_by_its_route_or_the_mark_of_a_headless_one(
    recipe: Any, mounted: Any, async_client: Any
) -> None:
    server, kinds = _host(recipe("myproject/run_kind.py"))
    mounted(server)
    ana, _ = await _people()
    await sync_to_async(async_client.force_login)(ana)

    for url, run, thread in (
        ("/agent/", "r1", "t1"),
        ("/agent/resume/r1/", "r2", "t1"),
        ("/agent/fork/r1/", "r3", "t2"),
    ):
        response = await _post(async_client, url, run, thread=thread)
        assert _events(await _drain(response))[-1]["type"] == "RUN_FINISHED"
    await AGUIHeadlessRunner(server).run_to_first_stop("host", "Go on.", ana, timeout=60)

    assert kinds == ["endpoint", "resume", "fork", "headless"]


async def test_a_persons_queued_run_reads_as_a_headless_one(
    recipe: Any, mounted: Any, async_client: Any
) -> None:
    class _Late:
        def enqueue(self, *args: Any, **kwargs: Any) -> str:
            return queue.enqueue(*args, **kwargs)

    server, kinds = _host(recipe("myproject/run_kind.py"), _Late())
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    mounted(server)
    ana, _ = await _people()
    await sync_to_async(async_client.force_login)(ana)

    response = await _post(async_client, "/agent/", "r1", detach=True)
    await queue.work()

    assert response.json() == {"thread_id": "t1", "run_id": "r1"}
    assert kinds == ["headless"]


async def test_a_saved_widgets_read_has_the_name_of_its_own_route(
    recipe: Any, mounted: Any, async_client: Any
) -> None:
    page, ana, kinds = recipe("myproject/run_kind.py"), await widgets.person("ana"), []

    def noted(request: Any) -> Any:
        deps = page.build_deps(request)
        kinds.append(deps.run_kind)
        return deps

    mounted(widgets.serve(deps_factory=noted))
    widget = await widgets.saved(ana)
    await sync_to_async(async_client.force_login)(ana)

    response = await async_client.post(
        f"/agent/widgets/{widget.pk}/refresh/", {}, content_type="application/json"
    )

    assert (response.status_code, kinds) == (200, ["widget_refresh"])


def test_a_request_built_without_routing_has_no_route() -> None:
    assert _request().resolver_match is None


class _Ending(AbstractCapability[Any]):
    """Notes what the end of a run raised, and how much of the thread is stored by then."""

    def __init__(self) -> None:
        self.raised: list[str] = []
        self.answered: list[bool] = []

    async def wrap_run(self, ctx: Any, *, handler: Any) -> Any:
        try:
            return await handler()
        except BaseException as error:
            self.raised.append(type(error).__name__)
            raise
        finally:
            self.answered.append(await _is_answered(ctx.deps.call_context["request"]))


async def _is_answered(request: Any) -> bool:
    stored = await DefaultConversationStore().load("t1", request=request)
    messages = [] if stored is None else stored.messages
    return any(message.get("role") == "assistant" for message in messages)


def _ends(how: str) -> FunctionModel:
    async def stream(messages: list[Any], info: Any) -> Any:
        yield "partial answer"
        if how == "error":
            raise RuntimeError("the provider broke off")
        if how == "waiting":
            yield {0: DeltaToolCall(name="wipe", json_args="{}", tool_call_id="c1")}
        if how in ("cancelled", "timed_out"):
            await asyncio.Event().wait()

    return FunctionModel(stream_function=stream)


def _ending_server(how: str, run_store: Any, *capabilities: Any, **options: Any) -> AGUIServer:
    registry = ToolRegistry()

    @tool(registry, destructive=True)
    def wipe() -> str:
        """Wipe everything."""
        raise AssertionError("it waits for an approval")

    config = build_ag_ui_config(
        heartbeat_seconds=0,
        run_timeout_seconds=1 if how == "timed_out" else 60,
        tool_guard=ToolGuardConfig(enabled=True),
    )
    return AGUIServer(
        registry,
        model=_ends(how),
        config=config,
        conversation_store=DefaultConversationStore(),
        run_store=run_store,
        step_store=DefaultStepStore,
        capabilities=list(capabilities),
        **options,
    )


def _said(caplog: Any) -> list[str]:
    return [record.message for record in caplog.records if record.name == "myproject.runs"]


@pytest.mark.parametrize(
    ("how", "wrapped", "raised"),
    [
        ("completed", "completed", []),
        ("waiting", "waiting", []),
        ("error", "error", ["RuntimeError"]),
        ("cancelled", "cut off", ["CancelledError"]),
        ("timed_out", "cut off", ["CancelledError"]),
    ],
)
async def test_both_hooks_say_once_how_a_run_ended(
    recipe: Any, caplog: Any, how: str, wrapped: str, raised: list[str]
) -> None:
    store = recipe("myproject/run_store.py").NotifyingRunStore()
    ending = _Ending()
    logs_end = recipe("myproject/run_end.py").LogRunEnd()
    server = _ending_server(how, store, logs_end, ending)
    caplog.set_level(logging.INFO, "myproject.runs")

    if how == "cancelled":
        # The response is not kept: while it is referred to, closing its stream ends nothing.
        stream = await _started(await _route(server, "endpoint")(_request()))
        await stream.aclose()
    else:
        await _run(server)
    for _ in range(300):
        if len(_said(caplog)) == 2:
            break
        await asyncio.sleep(0.01)

    assert _said(caplog) == [f"run r1: {wrapped}", f"run r1 of user 1: {how}"]
    assert ending.raised == raised


async def test_only_finish_comes_after_the_answer_is_stored(recipe: Any) -> None:
    ending, stored = _Ending(), []

    class _Looks(recipe("myproject/run_store.py").NotifyingRunStore):
        async def finish(self, *args: Any, request: Any, **kwargs: Any) -> bool:
            stored.append(await _is_answered(request))
            return await super().finish(*args, request=request, **kwargs)

    await _run(_ending_server("completed", _Looks(), ending))

    assert (ending.answered, stored) == ([False], [True])


async def test_a_run_that_lost_its_thread_is_not_told_of(recipe: Any, caplog: Any) -> None:
    store = recipe("myproject/run_store.py").NotifyingRunStore()
    caplog.set_level(logging.INFO, "myproject.runs")

    recorded = await store.finish("t1", "r1", "completed", request=_request())

    assert (recorded, _said(caplog)) == (False, [])


async def test_an_anonymous_run_is_heard_of_by_the_capability_alone(
    recipe: Any, caplog: Any
) -> None:
    store = recipe("myproject/run_store.py").NotifyingRunStore()
    logs_end = recipe("myproject/run_end.py").LogRunEnd()
    server = _ending_server("completed", store, logs_end, require_authenticated=False)
    caplog.set_level(logging.INFO, "myproject.runs")

    await _run(server, AnonymousUser())

    assert _said(caplog) == ["run r1: completed"]


async def test_only_the_capabilitys_own_exception_ends_the_run() -> None:
    class _BrokenStore(DefaultRunStore):
        async def finish(self, *args: Any, **kwargs: Any) -> bool:
            await super().finish(*args, **kwargs)
            raise RuntimeError("the notifier is down")

    class _BrokenEnd(AbstractCapability[Any]):
        async def wrap_run(self, ctx: Any, *, handler: Any) -> Any:
            await handler()
            raise RuntimeError("the notifier is down")

    stored = await _run(_ending_server("completed", _BrokenStore()))
    wrapped = await _run(_ending_server("completed", None, _BrokenEnd()))

    assert [events[-1]["type"] for events in (stored, wrapped)] == ["RUN_FINISHED", "RUN_ERROR"]


_A_RUN_IN_ITS_OWN_PROCESS = """
import asyncio, logging, os, sys
import django
from django.conf import settings
settings.DATABASES["default"]["NAME"] = sys.argv[2]
django.setup()
from django.core.management import call_command
call_command("migrate", verbosity=0)
from pydantic_ai.models.function import FunctionModel
from tests.test_the_documented_recipes import _BLOCKS, _run
from django_ag_ui import AGUIServer, ToolRegistry
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config

logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(name)s %(message)s")
page = {}
for name in ("myproject/run_store.py", "myproject/run_end.py"):
    exec(_BLOCKS[name], page)

async def stream(messages, info):
    yield "partial answer"
    if sys.argv[1] == "dies":
        os._exit(9)

server = AGUIServer(
    ToolRegistry(),
    model=FunctionModel(stream_function=stream),
    config=build_ag_ui_config(heartbeat_seconds=0),
    run_store=page["NotifyingRunStore"](),
    capabilities=[page["LogRunEnd"]()],
)
asyncio.run(_run(server))
"""


@pytest.mark.parametrize(
    ("fate", "code", "said"),
    [
        ("lives", 0, ["run r1: completed", "run r1 of user 1: completed"]),
        ("dies", 9, []),
    ],
)
def test_neither_hook_is_called_when_the_process_dies(
    fate: str, code: int, said: list[str], tmp_path: Path
) -> None:
    done = subprocess.run(
        [sys.executable, "-c", _A_RUN_IN_ITS_OWN_PROCESS, fate, str(tmp_path / "db")],
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).parents[1],
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "tests.conftest_settings"},
    )

    lines = [line for line in done.stdout.splitlines() if line.startswith("myproject.runs ")]
    assert (done.returncode, lines) == (code, [f"myproject.runs {line}" for line in said]), (
        done.stderr
    )


def _documented_test(recipe: Any, mounted: Any, name: str) -> Any:
    mounted(recipe("myproject/agent.py").server)
    return getattr(recipe("tests/test_agent.py"), name)


async def test_the_documented_test_of_an_answer_passes(
    recipe: Any, mounted: Any, async_client: Any, monkeypatch: Any
) -> None:
    documented = _documented_test(recipe, mounted, "test_the_agent_answers")

    await documented(async_client, monkeypatch)


async def test_the_documented_test_of_a_stored_thread_passes(
    recipe: Any, mounted: Any, async_client: Any
) -> None:
    documented = _documented_test(recipe, mounted, "test_a_stored_thread_is_served")

    await documented(async_client)


async def test_a_test_model_calls_every_tool_it_is_offered_unless_told(recipe: Any) -> None:
    ana, _ = await _people()
    page = recipe("myproject/agent.py")

    page.model.wrapped = TestModel()
    every = await _called(page.server, ana)
    page.model.wrapped = TestModel(call_tools=[])
    none = await _called(page.server, ana)

    assert (every, none) == ({"look_up"}, set())


def test_the_real_model_wants_its_key_at_import(recipe: Any, monkeypatch: Any) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY")

    with pytest.raises(UserError, match="ANTHROPIC_API_KEY"):
        recipe("myproject/agent.py")


async def test_the_model_reads_stored_messages_in_a_headless_run_and_not_in_a_plain_post() -> None:
    read: list[str] = []

    async def stream(messages: list[Any], info: Any) -> Any:
        read.append(repr(messages))
        yield "done"

    server = AGUIServer(
        ToolRegistry(),
        id="host",
        model=FunctionModel(stream_function=stream),
        config=build_ag_ui_config(heartbeat_seconds=0),
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        step_store=DefaultStepStore,
    )
    ana, _ = await _people()
    asked = [{"id": "u0", "role": "user", "content": "Where is order 7?"}]
    await server.conversation_store.save(Conversation("t1", asked), request=_request(ana))

    await AGUIHeadlessRunner(server).run_to_first_stop(
        "host", "Go on.", ana, timeout=60, thread_id="t1"
    )
    await server.conversation_store.save(Conversation("t1", asked), request=_request(ana))
    await _run(server, ana)

    assert ["order 7" in messages for messages in read] == [True, False]
