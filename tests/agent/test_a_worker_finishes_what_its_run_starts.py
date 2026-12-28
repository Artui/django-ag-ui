from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.utils import timezone
from django_service_specs import Unrestricted, adispatch, dispatch
from django_spec_agents.child_sessions.child_sessions_toolset import ChildSessionsToolset
from django_spec_agents.child_sessions.drain_inbound import DrainInbound
from django_spec_agents.child_sessions.types.child_session_limits import ChildSessionLimits
from django_spec_agents.child_sessions.types.inbound_kind import InboundKind
from django_spec_agents.child_sessions.waking_inbound_queue import WakingInboundQueue
from django_spec_agents.contrib.store.default_child_session_index import DefaultChildSessionIndex
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.headless.run_headless import run_headless
from django_spec_agents.headless.types.headless_firing import HeadlessFiring
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.work_items import WorkQueue, WorkRefusedError
from django_spec_agents.work_items.enqueue_work import enqueue_work
from django_spec_agents.work_items.run_work_item import run_work_item
from django_spec_agents.work_items.settle_stranded_work import settle_stranded_work
from django_spec_agents.work_items.types.work_state import WorkState
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from django_ag_ui import AGUIServer, ToolRegistry
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.run_owner import RunOwner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.job_clock import JobClock
from tests.agent.worker_queue import WorkerQueue
from tests.agentapp.models import TeamAgent, TeamWork
from tests.agentapp.team import named_agent, person
from tests.authed_request_factory import authenticated_user
from tests.move_the_clock_on import move_the_clock_on

_Says = Callable[[int], Awaitable[Any]]
_DONE, _CUT = RunOutcome.COMPLETED, RunOutcome.CANCELLED


class _Runs(DefaultRunStore):
    """Records how each run ended, by its thread."""

    def __init__(self) -> None:
        super().__init__()
        self.ended: list[tuple[str, RunOutcome]] = []

    async def finish(self, thread_id: str, run_id: str, outcome: RunOutcome, **kwargs: Any) -> Any:
        self.ended.append((thread_id, outcome))
        return await super().finish(thread_id, run_id, outcome, **kwargs)


class _Team:
    """One mount per agent, each with one thread named after it, woken through a host's queue."""

    def __init__(
        self, *, reads: bool = True, user: Any = None, work_items: Any = None, **says: _Says
    ) -> None:
        self.user = user or authenticated_user()
        self.reads, self.work_items = reads, work_items
        self.store, self.runs = DefaultConversationStore(), _Runs()
        self.inbox = DefaultInboundQueue()
        self.queue: Any = WakingInboundQueue(
            self.inbox,
            runner=None,
            runs=self.runs,
            timeout=5,
            conversations=dict.fromkeys(says, self.store),
        )
        self.turns = dict.fromkeys(says, 0)
        self.servers = [self._mount(agent, say) for agent, say in says.items()]
        # The host's runner, and in `work` the worker's own: nothing kept on one is on the other.
        self.queue.runner = AGUIHeadlessRunner(*self.servers)

    def _mount(self, agent: str, say: _Says) -> AGUIServer:
        async def answer(messages: list[Any], info: AgentInfo) -> Any:
            self.turns[agent] += 1
            yield await say(self.turns[agent])

        return AGUIServer(
            ToolRegistry(),
            model=FunctionModel(stream_function=answer),
            csrf_exempt=True,
            conversation_store=self.store,
            step_store=DefaultStepStore,
            run_store=self.runs,
            capabilities=[DrainInbound(self.queue, agent)] if self.reads else [],
            toolsets=[
                ChildSessionsToolset(
                    agent,
                    agents={"helper": "Looks things up."},
                    runner=self,  # type: ignore[arg-type]  # as a host's late-bound runner
                    index=DefaultChildSessionIndex(self.runs),
                    queue=self.queue,
                    limits=ChildSessionLimits(timeout=5),
                )
            ],
            config=build_ag_ui_config(heartbeat_seconds=0),
            id=agent,
            inbound_queue=self.queue,
            work_items=self.work_items,
        )

    async def start(self, *args: Any, **options: Any) -> Any:
        """Start a run on the host's runner, for a toolset built before it."""
        return await self.queue.runner.start(*args, **options)

    @property
    def request(self) -> Any:
        return self.servers[0].headless_request(self.user)

    async def keep(self, *agents: str) -> None:
        """Store each agent's thread, so that a message may wake it."""
        for agent in agents:
            kept = Conversation(f"t-{agent}", owner_id=str(self.user.pk))
            await self.store.save(kept, request=self.request)

    async def tell(self, agent: str) -> None:
        thread = ThreadRef(f"t-{agent}", agent)
        await self.queue.enqueue(thread, InboundKind.STEER, {"text": "hi"}, request=self.request)

    async def unread(self, agent: str) -> int:
        return len(await self.inbox.pending(ThreadRef(f"t-{agent}", agent), request=self.request))

    async def run(self, agent: str, *, timeout: float = 5, parent: str | None = None) -> RunOutcome:
        """Run ``agent`` to its first stop on this loop, on a runner that is not the host's."""
        asks = None if parent is None else ThreadRef(f"t-{parent}", parent)
        lineage = None if asks is None else ChildLineageRecord(asks, 1, [], [])
        firing = HeadlessFiring(agent, "do it", timeout, f"t-{agent}", asks, lineage)
        spec = run_headless(AGUIHeadlessRunner(*self.servers), permissions=[Unrestricted()])
        result = await adispatch(spec, principal=self.user, arguments=asdict(firing))
        return result.value.outcome

    def work(self, agent: str, **options: Any) -> RunOutcome:
        """`run` as a worker does it: from sync code, on a loop that closes behind it."""
        return async_to_sync(self.run)(agent, **options)

    async def said(self, agent: str) -> str:
        """The last message the agent's thread stores."""
        stored = await self.store.load(f"t-{agent}", request=self.request)
        assert stored is not None
        return str(stored.messages[-1]["content"])


async def _slowly(turn: int) -> str:
    await asyncio.sleep(0.2)
    return f"reply {turn}"


async def _at_once(turn: int) -> str:
    return f"done {turn}"


@pytest.mark.django_db(transaction=True)
def test_the_asking_threads_reply_is_finished_and_stored_when_the_job_returns() -> None:
    team = _Team(planner=_slowly, helper=_at_once)
    async_to_sync(team.keep)("planner")

    outcome = team.work("helper", parent="planner")

    assert outcome is _DONE
    assert team.runs.ended == [("t-helper", _DONE), ("t-planner", _DONE)]
    assert async_to_sync(team.said)("planner") == "reply 1"
    assert async_to_sync(team.unread)("planner") == 0


@pytest.mark.django_db(transaction=True)
def test_a_reply_that_wakes_a_further_thread_has_that_one_finished_too() -> None:
    async def passes_on(turn: int) -> str:
        await team.tell("archivist")
        return "passed on"

    team = _Team(planner=passes_on, helper=_at_once, archivist=_slowly)
    async_to_sync(team.keep)("planner", "archivist")

    team.work("helper", parent="planner")

    assert sorted(team.runs.ended) == [
        ("t-archivist", _DONE),
        ("t-helper", _DONE),
        ("t-planner", _DONE),
    ]
    assert async_to_sync(team.said)("archivist") == "reply 1"


@pytest.mark.django_db(transaction=True)
def test_a_child_session_a_workers_run_starts_is_finished_and_its_report_answered() -> None:
    async def delegates(turn: int) -> Any:
        if turn == 1:
            args = '{"agent": "helper", "prompt": "look it up"}'
            return {0: DeltaToolCall(name="start_session", json_args=args, tool_call_id="c1")}
        return f"planned {turn}"

    team = _Team(planner=delegates, helper=_slowly)

    outcome = team.work("planner")

    assert outcome is _DONE
    assert [ended for _, ended in team.runs.ended] == [_DONE] * 3
    assert team.turns == {"planner": 3, "helper": 1}
    assert async_to_sync(team.said)("planner") == "planned 3"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("pair", [("planner", "helper"), ("planner", "planner")])
def test_threads_that_wake_each_other_end_with_the_jobs_timeout(
    pair: tuple[str, str], caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = JobClock(monkeypatch)

    def tells(agent: str) -> _Says:
        async def say(turn: int) -> str:
            if turn == 4:
                clock.skip(60)
            if turn < 8:  # so that a job with no limit fails, not hangs
                await team.tell(agent)
            return f"told {turn}"

        return say

    one, other = pair
    # No run reads its inbox, so only a wake answers a message, never a run already going.
    team = _Team(reads=False, **{other: tells(one), one: tells(other)})
    async_to_sync(team.keep)("planner", "helper")

    outcome = team.work(one, timeout=60)

    assert outcome is _DONE
    assert team.turns == {one: 4, other: 4 if one == other else 3}
    assert _CUT not in [ended for _, ended in team.runs.ended]
    assert "has run for its timeout=" in caplog.text
    assert sum([async_to_sync(team.unread)(agent) for agent in {one, other}]) > 0


@pytest.mark.django_db(transaction=True)
def test_a_reply_still_running_at_the_jobs_timeout_is_finished(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replying: list[asyncio.Event] = []

    async def long(turn: int) -> str:
        replying[0].set()
        while not team.runs.ended:
            await asyncio.sleep(0.01)
        move_the_clock_on(monkeypatch, 10)
        await asyncio.sleep(0.01)  # so that a limit the clock has passed cuts this reply
        return "at last"

    async def asks(turn: int) -> str:
        replying.append(asyncio.Event())
        await team.tell("planner")
        await replying[0].wait()  # so that the reply starts while this run, and its limit, stand
        return "asked"

    team = _Team(planner=long, helper=asks)
    team.queue.timeout = 60  # the reply's own limit, which outlasts the job's
    async_to_sync(team.keep)("planner")

    team.work("helper", timeout=10)

    assert team.runs.ended == [("t-helper", _DONE), ("t-planner", _DONE)]
    assert async_to_sync(team.said)("planner") == "at last"


@pytest.mark.django_db(transaction=True)
def test_a_run_that_used_up_its_timeout_still_wakes_its_own_thread_and_the_one_that_asked() -> None:
    async def runs_out(turn: int) -> str:
        if turn == 1:
            await team.tell("helper")
            await asyncio.sleep(5)
        return "again"

    team = _Team(planner=_slowly, helper=runs_out, reads=False)
    async_to_sync(team.keep)("planner")

    outcome = team.work("helper", parent="planner", timeout=2)

    assert outcome is RunOutcome.TIMED_OUT
    assert ("t-helper", _DONE) in team.runs.ended
    assert ("t-planner", _DONE) in team.runs.ended


@pytest.mark.django_db(transaction=True)
def test_a_reply_past_the_jobs_timeout_cannot_start_another_run() -> None:
    refused: list[str] = []

    async def late(turn: int) -> str:
        await asyncio.sleep(0.6)
        try:
            await team.start("archivist", "go", team.user, timeout=5, thread_id="t-archivist")
        except RuntimeError as error:
            refused.append(str(error))
        return "late"

    team = _Team(planner=late, helper=_at_once, archivist=_at_once)
    async_to_sync(team.keep)("planner")

    team.work("helper", parent="planner", timeout=0.5)

    assert ["has run for its timeout=" in text for text in refused] == [True]
    assert team.turns["archivist"] == 0
    assert async_to_sync(team.runs.get)("t-archivist", request=team.request) is None


@pytest.mark.django_db(transaction=True)
def test_a_wake_through_a_queued_runner_is_enqueued_and_not_run_by_the_job() -> None:
    team = _Team(planner=_at_once, helper=_at_once)
    async_to_sync(team.keep)("planner")
    worker = WorkerQueue(AGUIHeadlessRunner(*team.servers))
    team.queue.runner = AGUIHeadlessRunner(*team.servers, queue=worker)

    team.work("helper", parent="planner")

    assert [params["thread_id"] for _, params, _ in worker.enqueued] == ["t-planner"]
    assert team.turns == {"planner": 0, "helper": 1}


@pytest.mark.django_db(transaction=True)
def test_a_reply_that_is_cancelled_leaves_the_jobs_own_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tasks: list[asyncio.Task[RunOutcome]] = []
    start = RunOwner.start

    def kept(self: RunOwner, *, outlives_caller: bool = False) -> asyncio.Task[RunOutcome]:
        task = start(self, outlives_caller=outlives_caller)
        if outlives_caller:
            tasks.append(task)
        return task

    async def cut(turn: int) -> str:
        await asyncio.sleep(0.1)
        tasks[0].cancel()
        await asyncio.sleep(5)
        return "never"

    monkeypatch.setattr(RunOwner, "start", kept)
    team = _Team(planner=cut, helper=_at_once)
    async_to_sync(team.keep)("planner")

    assert team.work("helper", parent="planner") is _DONE
    assert team.runs.ended == [("t-helper", _DONE), ("t-planner", _CUT)]


@pytest.mark.django_db(transaction=True)
def test_a_run_started_on_a_loop_of_its_own_is_not_the_jobs_to_finish() -> None:
    def elsewhere() -> None:
        asyncio.run(team.start("archivist", "go", team.user, timeout=5, thread_id="t-archivist"))

    async def starts(turn: int) -> str:
        await asyncio.to_thread(elsewhere)
        return "started"

    team = _Team(helper=starts, archivist=_slowly)

    assert team.work("helper") is _DONE
    assert team.runs.ended == [("t-archivist", _CUT), ("t-helper", _DONE)]


@pytest.mark.django_db(transaction=True)
async def test_what_a_returned_job_left_behind_is_a_job_of_its_own() -> None:
    left: list[contextvars.Context] = []

    async def leaves(turn: int) -> str:
        left.append(contextvars.copy_context())
        return "done"

    team = _Team(planner=_slowly, helper=leaves)
    await team.keep("planner")
    await team.run("helper")

    await asyncio.create_task(team.run("helper", parent="planner"), context=left[0])

    assert team.runs.ended[-1] == ("t-planner", _DONE)


@pytest.mark.django_db(transaction=True)
async def test_a_start_outside_a_job_returns_while_its_run_goes_on() -> None:
    team = _Team(helper=_slowly)

    await team.start("helper", "go", team.user, timeout=5, thread_id="t-helper")

    assert team.runs.ended == []
    others = asyncio.all_tasks() - {asyncio.current_task()}
    await asyncio.wait(others, timeout=5)
    assert team.runs.ended == [("t-helper", _DONE)]


@pytest.mark.django_db(transaction=True)
def test_a_child_and_its_parent_that_ask_and_answer_without_end_stop_with_the_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = JobClock(monkeypatch)

    async def asks(turn: int) -> Any:
        if turn == 3:
            clock.skip(60)
        if turn >= 8:  # so that a job with no limit fails, not hangs
            return "never"
        args = '{"question": "which?"}'
        return {0: DeltaToolCall(name="ask_parent", json_args=args, tool_call_id=f"q{turn}")}

    async def answers(turn: int) -> str:
        child, answer = ThreadRef("t-helper", "helper"), {"text": "that one"}
        if turn < 8:
            await team.queue.enqueue(child, InboundKind.ANSWER, answer, request=team.request)
        return "answered"

    team = _Team(planner=answers, helper=asks)
    async_to_sync(team.keep)("planner")

    outcome = team.work("helper", parent="planner", timeout=60)

    assert outcome is RunOutcome.WAITING
    assert team.turns == {"planner": 2, "helper": 3}
    assert _CUT not in [ended for _, ended in team.runs.ended]


@pytest.mark.django_db(transaction=True)
def test_mail_no_run_reads_wakes_its_thread_once_and_not_after_each_run() -> None:
    async def tells_itself(turn: int) -> str:
        if turn == 1:
            await team.tell("planner")
        return f"turn {turn}"

    team = _Team(planner=tells_itself, reads=False)

    team.work("planner", timeout=5)

    assert team.turns == {"planner": 2}
    assert async_to_sync(team.unread)("planner") == 1


def _work_for_a_planner(monkeypatch: pytest.MonkeyPatch, reply: _Says) -> tuple[_Team, TeamWork]:
    """A queued item for the helper, whose report the planner's thread answers with ``reply``."""
    user = person("ana")
    named_agent("triage", user)
    team = _Team(user=user, work_items=TeamWork, planner=reply, helper=_at_once)
    async_to_sync(team.keep)("planner")
    kept: Any = SimpleNamespace(enqueue=lambda *args, **options: "q-1")
    monkeypatch.setattr(TeamWork, "queue", WorkQueue(kept, "work"))
    asks = ThreadRef("t-planner", "planner")
    return team, enqueue_work(TeamWork, "triage", "do it", [("user", user.pk)], parent=asks)


def _deliver(team: _Team, item: TeamWork) -> Any:
    spec = run_work_item(TeamWork, team.queue.runner, timeout=5, queue=team.queue)
    return dispatch(spec, principal=team.user, arguments={"work_item_id": str(item.pk)})


@pytest.mark.django_db(transaction=True)
def test_a_work_item_has_ended_while_its_job_waits_for_the_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    async def replies(turn: int) -> str:
        await asyncio.sleep(0.1)
        seen.append((await TeamWork.objects.aget()).state)
        return "thanks"

    team, item = _work_for_a_planner(monkeypatch, replies)

    _deliver(team, item)

    assert seen == [WorkState.DONE]
    assert team.runs.ended[-1] == ("t-planner", _DONE)


@pytest.mark.django_db(transaction=True)
def test_the_reply_to_refused_work_is_finished_when_the_job_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    team, item = _work_for_a_planner(monkeypatch, _slowly)
    TeamWork.objects.update(chain=[["agent", "nobody"], ["user", str(team.user.pk)]])

    with pytest.raises(WorkRefusedError):
        _deliver(team, item)

    assert team.runs.ended == [("t-planner", _DONE)]
    assert async_to_sync(team.said)("planner") == "reply 1"


@pytest.mark.django_db(transaction=True)
def test_the_parent_of_work_refused_before_its_first_step_is_told_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def replies(turn: int) -> str:
        long_ago = timezone.now() - timedelta(minutes=5)
        await TeamWork.objects.aupdate(started_at=long_ago)
        swept = await sync_to_async(settle_stranded_work)(TeamWork, timeout=5, queue=team.queue)
        seen.append(((await TeamWork.objects.aget()).state, swept))
        return "thanks"

    team, item = _work_for_a_planner(monkeypatch, replies)
    claim = team.runs.claim

    async def disabled_then_claimed(thread_id: str, *args: Any, **options: Any) -> Any:
        if thread_id == item.thread_id:
            await TeamAgent.objects.aupdate(enabled=False)
        return await claim(thread_id, *args, **options)

    monkeypatch.setattr(team.runs, "claim", disabled_then_claimed)

    _deliver(team, item)

    assert seen == [(WorkState.FAILED, [])]


@pytest.mark.django_db(transaction=True)
def test_the_reply_to_work_settled_as_stranded_is_finished_when_the_sweep_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    team, item = _work_for_a_planner(monkeypatch, _slowly)
    began = timezone.now() - timedelta(minutes=5)
    TeamWork.objects.update(state=WorkState.RUNNING, started_at=began)

    assert settle_stranded_work(TeamWork, timeout=5, queue=team.queue) == [item]

    assert team.runs.ended == [("t-planner", _DONE)]
    assert async_to_sync(team.said)("planner") == "reply 1"


@pytest.mark.django_db(transaction=True)
def test_a_reply_to_a_message_sent_outside_a_run_is_cut_as_the_senders_loop_closes() -> None:
    team = _Team(planner=_slowly)
    async_to_sync(team.keep)("planner")

    async_to_sync(team.tell)("planner")

    assert team.runs.ended == [("t-planner", _CUT)]
