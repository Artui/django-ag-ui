from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import UserPromptPart
from pydantic_ai.models.function import FunctionModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.is_start_save import is_start_save
from tests.agent.replay.step import Step
from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_killed_run_is_read_from_its_log import _Played
from tests.agent.test_agui_view import _drain, _post
from tests.agent.test_resumed_history_through_the_view import _body, _user
from tests.stored_messages import without_saved_run

pytestmark = pytest.mark.django_db(transaction=True)


class _RefusesStarts(DefaultConversationStore):
    async def save(self, conversation: Any, **options: Any) -> Any:
        if is_start_save(conversation):
            raise RuntimeError("the host's own save failed")
        return await super().save(conversation, **options)

    async def save_existing(self, conversation: Any, **options: Any) -> bool:
        if is_start_save(conversation):
            raise RuntimeError("the host's own save failed")
        return await self._save_existing_offered(conversation, **options)


class _Thread:
    """A thread whose model answers the prompts named in ``gates`` once each is let go."""

    def __init__(self, store: DefaultConversationStore, *, logs: bool) -> None:
        self.store = store
        self.gates: dict[str, asyncio.Event] = {}
        self.reached = {name: asyncio.Event() for name in ("a", "b")}
        server = AGUIServer(
            ToolRegistry(),
            model=FunctionModel(stream_function=self._answer),
            csrf_exempt=True,
            conversation_store=store,
            step_store=DefaultStepStore,
            run_store=DefaultRunStore() if logs else None,
            config=build_ag_ui_config(heartbeat_seconds=0),
        )
        self._routes = {route.name: route.callback for route in server.urls[0]}

    async def _answer(self, messages: Any, info: Any) -> Any:
        prompts = [p for m in messages for p in m.parts if isinstance(p, UserPromptPart)]
        said = str(prompts[-1].content)
        if said in self.gates:
            self.reached[said].set()
            await self.gates[said].wait()
        yield f"to {said}"

    async def run(self, said: str, source: str | None = None) -> str:
        request = _post(_body([_user(f"u-{said}", said)], run_id=f"r-{said}"))
        resumed = {"resume_from": source} if source else {}
        response = await self._routes["resume" if source else "endpoint"](request, **resumed)
        if not response.streaming:
            return str(response.status_code)
        return "RUN_ERROR" if "RUN_ERROR" in await _drain(response) else "ran"

    async def told(self) -> list[Any]:
        row = await self.store.load("t1", request=_post(b"{}"))
        return [message["content"] for message in without_saved_run(row.messages)]


@pytest.mark.parametrize("logs", [True, False], ids=["run-store", "no-run-store"])
async def test_a_run_goes_on_where_the_save_of_its_start_failed(
    logs: bool, caplog: pytest.LogCaptureFixture
) -> None:
    thread = _Thread(_RefusesStarts(), logs=logs)

    with caplog.at_level(logging.ERROR):
        assert await thread.run("one") == "ran"
        assert await thread.run("two", "r-one") == "ran"

    assert "the start of run r-two was not stored" in caplog.messages
    assert await thread.told() == ["one", "to one", "two", "to two"]


@pytest.mark.parametrize("last", ["a", "b"])
async def test_of_two_runs_in_progress_the_last_to_end_is_stored_and_each_resumes(
    last: str,
) -> None:
    thread = _Thread(DefaultConversationStore(), logs=False)
    await thread.run("one")
    thread.gates = {"a": asyncio.Event(), "b": asyncio.Event()}
    runs = {}
    for name in ("a", "b"):
        runs[name] = asyncio.create_task(thread.run(name, "r-one"))
        await thread.reached[name].wait()

    for name in sorted(runs, key=last.__eq__):
        thread.gates[name].set()
        assert await runs[name] == "ran"
        assert await thread.told() == ["one", "to one", name, f"to {name}"]
    thread.gates = {}

    for name in ("a", "b"):
        assert await thread.run(f"after {name}", f"r-{name}") == "ran"
        ended = [name, f"to {name}", f"after {name}", f"to after {name}"]
        assert await thread.told() == ["one", "to one", *ended]


async def test_a_run_refused_beside_one_in_progress_leaves_its_row() -> None:
    thread = _Thread(DefaultConversationStore(), logs=True)
    await thread.run("one")
    thread.gates = {"a": asyncio.Event()}
    going = asyncio.create_task(thread.run("a", "r-one"))
    await thread.reached["a"].wait()

    assert await thread.run("b", "r-one") == "409"

    assert await thread.told() == ["one", "to one", "a"]
    thread.gates["a"].set()
    assert await going == "ran"
    assert await thread.told() == ["one", "to one", "a", "to a"]


async def test_an_edit_refused_after_a_killed_run_leaves_the_row_that_run_began() -> None:
    played = _Played(keep=2)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", "u3", "send A2 KILLED")
    request = _post(b"{}")
    request.user = played.user
    store = played._player._worker.conversations
    began = await store.load("t1", request=request)
    edit = [{"id": "u2", "role": "user", "content": "u2 edited"}]
    step = Step("r3", "r2", kind="", posted=edit, whole=False, script=["A3"], killed=False)

    await saved_by_an_older_release()
    outcome = await played._player.run(step, kills=True)

    assert outcome["took"].startswith("refused")
    left = await store.load("t1", request=request)
    assert is_start_save(began)
    assert left == began
