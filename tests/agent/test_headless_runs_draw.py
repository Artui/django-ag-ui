from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.routines.run_agent_spec import run_agent_spec
from django_spec_agents.routines.types.routine_firing import RoutineFiring
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import A2UI_SCHEMA_CONTEXT_DESCRIPTION
from tests.routineapp.models import TeamRoutine
from tests.widgetapp.people import TOTAL, Compiler, Orders, asking, chat, person, read, send, serve

pytestmark = pytest.mark.django_db(transaction=True)
_FIXTURE = Path(__file__).parent.parent / "fixtures/a2ui_middleware/basic_catalog_1_0.json"
CATALOG: dict[str, Any] = json.loads(_FIXTURE.read_text())
_POSTED = _FIXTURE.parent.parent / "a2ui_web_component_catalog_0_41_0.json"
MOUNTS = CATALOG | {"catalogId": "https://example.com/mounts.json"}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def _mount(**options: Any) -> AGUIServer:
    stores = {
        "id": "helper",
        "conversation_store": DefaultConversationStore(),
        "run_store": DefaultRunStore(),
    }
    return serve(**(stores | options))


async def _fired(server: AGUIServer, user: Any, thread: str = "t1") -> None:
    stop = await AGUIHeadlessRunner(server).run_to_first_stop(
        "helper", "How is this month?", user, timeout=5, thread_id=thread
    )
    assert stop.outcome is RunOutcome.COMPLETED


async def _drawn_with(server: AGUIServer, user: Any) -> str:
    """The catalog id of the surface the thread's run drew, as a widget saved from it holds."""
    response = await send(server, user, "post", "widgets/", asking(mode="snapshot"))
    assert response.status_code == 201, response.content
    return read(await send(server, user, "get", f"widgets/{read(response)['id']}/"))["catalogId"]


def _noting(seen: list[tuple[list[str], str]]) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        seen.append(([tool.name for tool in info.function_tools], info.instructions or ""))
        yield "Plain text."

    return FunctionModel(stream_function=stream)


async def test_a_headless_run_draws_with_the_mounts_catalog() -> None:
    ana, server = await person("ana"), _mount(a2ui_catalog=MOUNTS)

    await _fired(server, ana)

    assert await _drawn_with(server, ana) == MOUNTS["catalogId"]


async def test_a_headless_run_reads_the_catalog_as_a_page_posts_it() -> None:
    ana, seen, posted = await person("ana"), [], json.loads(_POSTED.read_text())["value"]
    server = _mount(model=_noting(seen), a2ui_catalog=json.loads(posted))

    await _fired(server, ana)

    ((offered, instructions),) = seen
    assert "render_a2ui" in offered
    assert posted in instructions


async def test_a_catalog_may_come_from_the_runs_request() -> None:
    ana, bob, asked = await person("ana"), await person("bob"), []

    def catalog(request: Any) -> dict[str, Any] | None:
        asked.append(request.user)
        return MOUNTS if request.user == ana else None

    seen: list[tuple[list[str], str]] = []
    server = _mount(model=_noting(seen), a2ui_catalog=catalog)
    await _fired(server, ana, "t1")
    await _fired(server, bob, "t2")

    assert asked == [ana, bob]
    assert ["render_a2ui" in offered for offered, _ in seen] == [True, False]


async def test_a_page_keeps_drawing_with_the_catalog_it_posts() -> None:
    ana, server = await person("ana"), _mount(a2ui_catalog=MOUNTS)

    await chat(server, ana)

    assert await _drawn_with(server, ana) == CATALOG["catalogId"]


async def test_a_page_that_posts_no_catalog_is_offered_no_surface() -> None:
    ana, seen = await person("ana"), []

    await chat(_mount(model=_noting(seen), a2ui_catalog=MOUNTS), ana, context=[])

    assert "render_a2ui" not in seen[0][0]


@pytest.mark.parametrize(
    ("value", "drawn"),
    [(json.dumps(CATALOG), CATALOG["catalogId"]), ("{}", MOUNTS["catalogId"])],
    ids=["usable", "unusable"],
)
async def test_a_headless_input_with_a_usable_catalog_keeps_it(value: str, drawn: str) -> None:
    ana, server = await person("ana"), _mount(a2ui_catalog=MOUNTS)
    runner = AGUIHeadlessRunner(server)
    _, request, run_input = runner._prepare("helper", "How?", ana, 5, "t1")
    entry = {"description": A2UI_SCHEMA_CONTEXT_DESCRIPTION, "value": value}
    run_input = type(run_input).model_validate(run_input.model_dump() | {"context": [entry]})

    owner = await server.start_headless(request, run_input, timeout=5)

    assert await owner.wait() is RunOutcome.COMPLETED
    assert await _drawn_with(server, ana) == drawn


async def test_a_host_tool_of_that_name_is_kept_and_the_catalog_left_out() -> None:
    ana, seen, hosts = await person("ana"), [], FunctionToolset(id="host")
    hosts.add_function(lambda: "drawn by the host", name="render_a2ui")
    config = build_ag_ui_config(a2ui_enabled=True, a2ui_catalog=MOUNTS)
    server = AGUIServer(
        ToolRegistry(),
        model=_noting(seen),
        config=config,
        toolsets=[hosts],
        id="helper",
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        step_store=DefaultStepStore,
    )

    await _fired(server, ana)

    ((offered, instructions),) = seen
    assert offered == ["render_a2ui"]
    assert MOUNTS["catalogId"] not in instructions


async def test_a_surface_a_routine_drew_is_saved_live_and_refreshed() -> None:
    ana, orders = await person("ana", last_name="ops"), Orders()
    server = _mount(orders=orders, compiler=Compiler({"/total": TOTAL}).model, a2ui_catalog=MOUNTS)
    routine = await TeamRoutine.objects.acreate(
        requester=ana,
        created_by=ana,
        name="standup",
        prompt="How is this month?",
        agent_id="helper",
        team="ops",
        schedule={"kind": "weekly", "weekdays": [0], "at": "08:00"},
        timezone="Europe/Paris",
    )
    firing = run_agent_spec(TeamRoutine, AGUIHeadlessRunner(server), timeout=5)
    await firing.service(ana, RoutineFiring(routine_id=routine.pk, thread_id="t1"))

    saved = read(await send(server, ana, "post", "widgets/", asking()), "saved")
    orders.rows["ana"] = [1, 2]
    refreshed = await send(server, ana, "post", f"widgets/{saved['id']}/refresh/")

    assert saved["paths"][0] == {"path": "/total", "binding": "bound"}
    assert read(refreshed, "refresh") == {
        "paths": [{"path": "/total", "status": "ok", "value": 3}],
        "version": 1,
    }


@pytest.mark.parametrize(
    "catalog",
    [
        "https://example.com/catalog.json",
        {"components": {}},
        {"catalogId": "", "components": {}},
        {"catalogId": "c", "components": []},
        {"catalogId": "c", "components": {"Text": "a string"}},
        {"catalogId": "c", "components": {"Text": {"props": {1, 2}}}},
    ],
    ids=["a-name", "no-id", "empty-id", "a-list", "a-string-component", "not-json"],
)
def test_a_catalog_no_run_could_use_is_refused_at_startup(catalog: Any) -> None:
    config = build_ag_ui_config(a2ui_enabled=True, a2ui_catalog=catalog)

    with pytest.raises(ImproperlyConfigured, match="a2ui_catalog"):
        serve(config=config)


async def test_a_callable_that_returns_an_unusable_catalog_fails_the_run() -> None:
    ana, server = await person("ana"), _mount(a2ui_catalog=lambda request: {"components": {}})

    with pytest.raises(ImproperlyConfigured, match="a2ui_catalog"):
        await _fired(server, ana)


@pytest.mark.parametrize(
    ("enabled", "options", "times"),
    [
        (True, {}, 1),
        (True, {"a2ui_catalog": CATALOG}, 0),
        (True, {"a2ui_catalog": lambda request: None}, 0),
        (True, {"run_store": None}, 0),
        (False, {}, 0),
    ],
    ids=["no-catalog", "a-catalog", "a-callable", "no-run-store", "off"],
)
def test_a_mount_whose_headless_runs_cannot_draw_says_so_once(
    enabled: bool, options: dict[str, Any], times: int, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="django_ag_ui.agent"):
        server = _mount(config=build_ag_ui_config(a2ui_enabled=enabled), **options)
        assert server.urls and server.urls

    said = [r.getMessage() for r in caplog.records if "a2ui_catalog" in r.getMessage()]
    assert len(said) == times
    assert all("'helper'" in message for message in said)


def test_the_catalog_comes_from_the_setting_and_an_override_wins() -> None:
    with override_settings(DJANGO_AG_UI={"A2UI": {"ENABLED": True, "CATALOG": CATALOG}}):
        assert build_ag_ui_config().a2ui_catalog == CATALOG
        assert build_ag_ui_config(a2ui_catalog=MOUNTS).a2ui_catalog == MOUNTS
        assert _mount(config=None, a2ui_catalog=MOUNTS)._config.a2ui_catalog == MOUNTS
