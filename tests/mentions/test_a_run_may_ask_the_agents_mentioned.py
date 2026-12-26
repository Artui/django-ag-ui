from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.work_items.delegation_toolset import DelegationToolset
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_ag_ui import agent_mention_source
from django_ag_ui.agent.build_client_context_toolset import TOOL_NAME
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.run_context_config import RunContextConfig
from tests.agent.team_mount import TeamMount
from tests.agentapp.models import TeamAgent, TeamWork
from tests.agentapp.team import named_agent, person
from tests.mentions.people import People, reference, said
from tests.mentions.test_a_hanging_resolve import _LIMIT, _Hung, _pass_the_run_limit
from tests.move_the_clock_on import move_the_clock_on

pytestmark = pytest.mark.django_db(transaction=True)


def _agent(handle: str) -> dict[str, Any]:
    return reference(id=handle, text=f"@{handle}", kind="agent")


def _mount(*mentions: Any, **options: Any) -> TeamMount:
    delegation = DelegationToolset("helper", work_items=TeamWork)
    return TeamMount(
        toolsets=[delegation], mentions=mentions or [agent_mention_source(TeamAgent)], **options
    )


@pytest.fixture
def ana() -> Any:
    user = person("ana")
    named_agent("triage", user)
    named_agent("billing", user)
    return user


@pytest.mark.parametrize("work_items", [TeamWork, None], ids=["runs the work", "only asks"])
async def test_a_run_may_hand_work_to_the_agents_mentioned_and_no_other(
    work_items: Any, ana: Any
) -> None:
    await sync_to_async(named_agent)("theirs", await sync_to_async(person)("bo", team="other"))
    mount = _mount(work_items=work_items)

    await mount.turn(ana, "t1", said("m1", _agent("triage"), _agent("theirs")))
    await mount.turn(ana, "t2", said("m1"), run_id="r2")

    assert [deps.mentioned_agents for deps in mount.ran] == [("triage",), ()]
    assert mount.offered == [["delegate_to"], []]
    assert "- @triage (kind: agent, id: triage): a named agent" in mount.told[0]
    assert "- not found or not permitted: @theirs" in mount.told[0]


async def test_access_taken_away_after_the_first_turn_refuses_on_the_next(ana: Any) -> None:
    mount = _mount()
    asked = said("m1", _agent("triage"))
    await mount.turn(ana, "t1", asked)
    await TeamAgent.objects.filter(handle="triage").aupdate(enabled=False)

    await mount.turn(ana, "t1", asked, said("m2"), run_id="r2")

    assert [deps.mentioned_agents for deps in mount.ran] == [("triage",), ()]
    assert mount.offered == [["delegate_to"], []]
    assert "- not found or not permitted: @triage" in mount.told[1]


async def test_a_plain_source_never_names_an_agent_to_hand_work_to(ana: Any) -> None:
    mount = _mount(People({"triage": "a text"}, kind="agent").source())

    await mount.turn(ana, "t1", said("m1", _agent("triage")))

    assert mount.ran[0].mentioned_agents == ()
    assert mount.offered == [[]]


async def test_one_trigger_finds_people_and_agents_and_only_agents_are_handed_work(
    ana: Any,
) -> None:
    people, agents = People({"triage": "a person"}), agent_mention_source(TeamAgent)

    def resolve(request: HttpRequest, refs: Any) -> Any:
        return {**agents.resolve(request, refs), **people.resolve(request, refs)}

    both = replace(agents, name="everyone", kinds=("person", "agent"), resolve=resolve)
    mount = _mount(both)

    refs = (reference(id="triage", kind="person"), _agent("billing"))
    await mount.turn(ana, "t1", said("m1", *refs))

    assert mount.ran[0].mentioned_agents == ("billing",)
    assert "a person" in mount.told[0]
    assert len(people.asked) == 1


async def test_the_deps_a_host_built_name_no_agent_of_their_own(ana: Any) -> None:
    def deps(request: HttpRequest) -> AgentDeps:
        return AgentDeps(user=request.user, mentioned_agents=("billing",))

    mount = _mount(deps_factory=deps)
    plain = TeamMount(deps_factory=deps)

    await mount.turn(ana, "t1", said("m1", _agent("triage")))
    await plain.turn(ana, "t2", run_id="r2")

    assert mount.ran[0].mentioned_agents == ("triage",)
    assert plain.ran[0].mentioned_agents == ("billing",)


async def test_on_the_tool_channel_agents_are_known_before_the_run_and_people_when_asked(
    ana: Any,
) -> None:
    context = RunContextConfig(
        client_context=True, attachment_manifest=True, max_chars=20000, delivery="tool"
    )
    people = People()
    mount = _mount(
        agent_mention_source(TeamAgent),
        people.source(trigger="#"),
        config=build_ag_ui_config(heartbeat_seconds=0, run_context=context),
    )

    await mount.turn(ana, "t1", said("m1", _agent("triage"), reference()))

    assert mount.offered == [["delegate_to", "get_client_context"]]
    assert people.asked == []


async def test_the_context_tool_says_it_tells_of_mentions_with_only_an_agent_source(
    ana: Any,
) -> None:
    described: list[str] = []

    async def answer(messages: list[Any], info: AgentInfo) -> Any:
        described.extend(t.description for t in info.function_tools if t.name == TOOL_NAME)
        yield "done"

    context = RunContextConfig(
        client_context=True, attachment_manifest=True, max_chars=20000, delivery="tool"
    )
    mount = _mount(
        model=FunctionModel(stream_function=answer),
        config=build_ag_ui_config(heartbeat_seconds=0, run_context=context),
    )

    await mount.turn(ana, "t1", said("m1", _agent("triage")))

    assert len(described) == 1
    assert "what the user mentioned" in described[0]


async def test_the_run_gets_only_the_time_the_lookup_left(
    ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    lookup, asked = _Hung(), asyncio.Event()

    async def hung_model(messages: list[Any], info: AgentInfo) -> Any:
        asked.set()
        await asyncio.Event().wait()
        yield "done"

    mount = _mount(
        replace(agent_mention_source(TeamAgent), resolve=lookup.resolve),
        model=FunctionModel(stream_function=hung_model),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=_LIMIT),
    )
    two_thirds = _LIMIT * 2 / 3

    turn = asyncio.ensure_future(mount.turn(ana, "t1", said("m1", _agent("triage"))))
    try:
        await asyncio.wait_for(lookup.asked.wait(), 10)

        move_the_clock_on(monkeypatch, two_thirds)
        lookup.release.set()
        await asyncio.wait_for(asked.wait(), 10)

        # Each move is short of the whole limit, so only the two together pass it.
        move_the_clock_on(monkeypatch, two_thirds)
        await asyncio.wait_for(turn, 5)
    finally:
        lookup.release.set()
        turn.cancel()

    state = await DefaultRunStore().get("t1", request=mount.server.headless_request(ana))
    assert len(mount.ran) == 1
    assert state is not None and state.reason is RunEndReason.TIMED_OUT


async def test_a_run_timeout_reaches_an_agent_source_that_hangs(
    ana: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    hung = _Hung()
    mount = _mount(
        replace(agent_mention_source(TeamAgent), resolve=hung.resolve),
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=_LIMIT),
    )

    turn = asyncio.ensure_future(mount.turn(ana, "t1", said("m1", _agent("triage"))))
    try:
        await asyncio.wait_for(hung.asked.wait(), 10)

        _pass_the_run_limit(monkeypatch)
        await asyncio.wait_for(turn, 5)
    finally:
        hung.release.set()
        turn.cancel()

    state = await DefaultRunStore().get("t1", request=mount.server.headless_request(ana))
    assert state is not None and state.reason is RunEndReason.TIMED_OUT
    assert (hung.count, hung.cut) == (1, 1)
    assert mount.ran == []
