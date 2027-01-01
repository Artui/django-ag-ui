from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django_service_specs import adispatch
from django_spec_agents.child_sessions.drain_inbound import DrainInbound
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.work_items import WorkQueue
from django_spec_agents.work_items.delegation_toolset import DelegationToolset
from django_spec_agents.work_items.run_work_item import run_work_item
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui import agent_mention_source
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from tests.agent.team_mount import TeamMount
from tests.agentapp.models import TeamAgent, TeamWork
from tests.agentapp.team import named_agent, person
from tests.mentions.people import reference, said

pytestmark = pytest.mark.django_db(transaction=True)

_ENQUEUED = "pydantic_ai_enqueued_messages"


def _events(body: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]


def _report(body: str) -> dict[str, Any]:
    """The one report a turn's stream tells the page of."""
    told = [
        entry
        for event in _events(body)
        if event.get("activityType") == _ENQUEUED
        for entry in event["content"]["messages"]
    ]
    (report,) = told
    return report


class _Desk:
    """A mount whose chat hands the first mentioned agent a task, and reads its report after."""

    def __init__(self) -> None:
        self.read: list[str] = []
        self.queue = queue = DefaultInboundQueue()
        self.mount = TeamMount(
            model=FunctionModel(stream_function=self._answer),
            inbound_queue=queue,
            capabilities=[DrainInbound(queue, "helper")],
            toolsets=[DelegationToolset("helper", work_items=TeamWork)],
            mentions=[agent_mention_source(TeamAgent)],
        )

    async def _answer(self, messages: list[Any], info: AgentInfo) -> Any:
        self.read.append(str(messages))
        mentioned = self.mount.ran[-1].mentioned_agents
        if mentioned and "ToolReturnPart" not in self.read[-1]:
            sent = json.dumps({"handle": mentioned[0], "task": "sum up the week"})
            yield {0: DeltaToolCall("delegate_to", sent, tool_call_id="c1")}
        else:
            yield "sales are up"

    async def hand_over(self, user: User, handle: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The receipt and the report, as the streams of the two turns carry them."""
        mention = reference(id=handle, text=f"@{handle}", kind="agent")
        asked = _events(await self.mount.turn(user, "t1", said("m1", mention)))
        (receipt,) = [json.loads(e["content"]) for e in asked if e["type"] == "TOOL_CALL_RESULT"]
        item = await TeamWork.objects.aget()
        runner = AGUIHeadlessRunner(self.mount.server)
        spec = run_work_item(TeamWork, runner, timeout=5, queue=self.queue)
        await adispatch(spec, principal=user, arguments={"work_item_id": str(item.pk)})
        return receipt, _report(await self.mount.turn(user, "t1", run_id="r2"))


@pytest.fixture
def ana(monkeypatch: pytest.MonkeyPatch) -> Any:
    kept: Any = SimpleNamespace(enqueue=lambda *args, **options: "q-1")
    monkeypatch.setattr(TeamWork, "queue", WorkQueue(kept, "work"))
    return person("ana")


async def test_the_receipt_and_the_report_carry_the_name_of_the_agent(ana: Any) -> None:
    await sync_to_async(named_agent)("weekly-7f3a", ana, name='Weekly "report"')
    desk = _Desk()

    receipt, report = await desk.hand_over(ana, "weekly-7f3a")

    assert (receipt["handle"], receipt["shown_name"]) == ("weekly-7f3a", 'Weekly "report"')
    task = report["metadata"]["task"]
    assert (task["agentName"], task["agentHandle"]) == ("helper", "weekly-7f3a")
    assert (task["shownName"], task["body"]) == ('Weekly "report"', "sales are up")
    assert 'agent_handle="weekly-7f3a"' in report["content"]


async def test_an_agent_without_a_name_is_told_of_as_before(ana: Any) -> None:
    await sync_to_async(named_agent)("triage", ana)

    receipt, report = await _Desk().hand_over(ana, "triage")

    assert (receipt["handle"], "shown_name" in receipt) == ("triage", False)
    task = report["metadata"]["task"]
    assert sorted(task) == ["agentName", "body", "outcome", "taskId", "threadId"]
    assert "agent_handle" not in report["content"]
