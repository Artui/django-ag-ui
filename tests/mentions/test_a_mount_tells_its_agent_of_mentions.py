from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import ModelMessage, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.run_context_config import RunContextConfig
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.mentions.people import People, reference, said

pytestmark = pytest.mark.django_db(transaction=True)

RESOLVED = "- @Ana Silva (kind: person, id: 42): Ana Silva, head of sales"


class _Mount:
    """A stored mount over ``people``, recording the block each run's channel carried."""

    def __init__(
        self,
        people: People,
        delivery: Any = "instructions",
        resolve: Any = None,
        calls: int = 1,
        **config: Any,
    ) -> None:
        self.calls = calls
        self.told: list[str] = []
        self.history = ""
        self.offered: list[str] = []
        run_context = RunContextConfig(
            client_context=True, attachment_manifest=True, max_chars=20000, delivery=delivery
        )
        self.server = AGUIServer(
            ToolRegistry(),
            model=FunctionModel(stream_function=self._answer),
            csrf_exempt=True,
            conversation_store=DefaultConversationStore(),
            step_store=DefaultStepStore,
            run_store=DefaultRunStore(),
            config=build_ag_ui_config(heartbeat_seconds=0, run_context=run_context, **config),
            mentions=[people.source(**({} if resolve is None else {"resolve": resolve}))],
        )

    async def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> Any:
        self.offered = [str(tool.description) for tool in info.function_tools]
        read = [p for p in messages[-1].parts if isinstance(p, ToolReturnPart)]
        if info.function_tools and not read:
            yield {
                n: DeltaToolCall(name="get_client_context", json_args="{}", tool_call_id=f"c{n}")
                for n in range(self.calls)
            }
            return
        self.history = str([message.parts for message in messages[:-1]])
        self.told.append(str(read[0].content) if read else info.instructions or "")
        yield "done"

    async def start(self, run_id: str, message: Any, route: str = "endpoint", **kwargs: Any) -> Any:
        """Post ``message`` as run ``run_id``, and answer the response."""
        body = {
            "threadId": kwargs.pop("thread_id", "t1"),
            "runId": run_id,
            "state": {},
            "messages": [message],
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        request = AuthedAsyncRequestFactory().post(
            "/agent/", data=json.dumps(body), content_type="application/json"
        )
        view = next(p for p in self.server.urls[0] if p.name == route).callback
        response = await view(request, **kwargs)
        assert response.status_code == 200
        return response

    async def run(self, run_id: str, message: Any, route: str = "endpoint", **kwargs: Any) -> str:
        """Post ``message`` as run ``run_id``, and answer what the model was told."""
        response = await self.start(run_id, message, route, **kwargs)
        streamed = b"".join([c if isinstance(c, bytes) else c.encode() async for c in response])
        assert b"RUN_FINISHED" in streamed
        return self.told[-1]


@pytest.mark.parametrize("delivery", ["instructions", "tool"])
async def test_a_mount_tells_its_agent_whom_a_message_mentions(delivery: str) -> None:
    people = People()

    told = await _Mount(people, delivery).run("r1", said("m1", reference()))

    assert RESOLVED in told
    assert people.requests[0].user.pk == 1


@pytest.mark.parametrize(
    ("route", "threads", "source"),
    [("resume", ("t1", "t1"), "r2"), ("fork", ("t2", "t3"), "r1")],
    ids=["resume", "fork"],
)
async def test_a_run_that_posts_only_its_new_turn_is_told_of_a_stored_mention(
    route: str, threads: tuple[str, str], source: str
) -> None:
    people = People()
    mount = _Mount(people)
    await mount.run("r1", said("m1", reference()))
    turns = [{"id": name, "role": "user", "content": "and now?"} for name in ("m2", "m3")]

    allowed = await mount.run("r2", turns[0], route, resume_from="r1", thread_id=threads[0])
    people.known.clear()
    revoked = await mount.run("r3", turns[1], route, resume_from=source, thread_id=threads[1])

    assert RESOLVED in allowed
    assert "head of sales" not in revoked
    assert "- not found or not permitted: @Ana Silva" in revoked


@pytest.mark.parametrize(("delivery", "kept"), [("instructions", False), ("tool", True)])
async def test_only_the_tool_channel_keeps_what_an_earlier_turn_resolved(
    delivery: str, kept: bool
) -> None:
    people = People()
    mount = _Mount(people, delivery)
    await mount.run("r1", said("m1", reference()))
    people.known.clear()
    turn = {"id": "m2", "role": "user", "content": "and now?"}

    told = await mount.run("r2", turn, "resume", resume_from="r1")

    assert "- not found or not permitted: @Ana Silva" in told
    assert "head of sales" not in told
    assert ("head of sales" in mount.history) is kept


async def test_the_context_tool_says_it_holds_what_a_message_mentions() -> None:
    mount = _Mount(People(), "tool")

    await mount.run("r1", said("m1", reference()))

    assert ["the user mentioned" in text for text in mount.offered] == [True]
