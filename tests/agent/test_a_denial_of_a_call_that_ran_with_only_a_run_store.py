from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry
from pydantic_ai import FunctionToolset, Tool

from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _APPROVED,
    _PURGE,
    _answer,
    _asks,
    _exchange,
    _Purges,
)
from tests.agent.test_agui_view import _drain
from tests.agent.test_an_approval_posted_with_the_whole_thread import _POSTED, _refused, _thread
from tests.agent.test_queued_browser_start import _post
from tests.agent.test_resumed_history_through_the_view import _body, _frames, _user
from tests.move_the_clock_on import move_the_clock_on

pytestmark = pytest.mark.django_db(transaction=True)

_DENIED = _answer("c-purge", approved=False)
_CANCELLED = {"interruptId": "int-c-purge", "status": "cancelled"}
_each_denial = pytest.mark.parametrize("denial", [_DENIED, _CANCELLED], ids=["denied", "cancelled"])
_TOLD = ("result", "c-purge", "Cancelled by user.")
_TWICE = ("purge", {"target": "logs"}, "c-logs")


class _Reads(DefaultRunStore):
    """The run store, listing the runs whose log was read."""

    def __init__(self) -> None:
        super().__init__()
        self.logs: list[str] = []

    async def read(self, run_id: str, **options: Any) -> list[RunLogEntry]:
        self.logs.append(run_id)
        assert len(self.logs) < 20, "reads the same logs without end"
        return await super().read(run_id, **options)


async def _with_only_a_run_store(*calls: Any, **options: Any) -> tuple[_Purges, _Reads]:
    runs = _Reads()
    return await _thread("runs", *calls, run_store=runs, **options), runs


async def _taken(thread: _Purges, run_id: str, *messages: Any, **extra: Any) -> None:
    """Post a request that has to be taken, with ``extra`` in its body, and run it to its end."""
    body = json.loads(_body(list(messages), run_id=run_id))
    response = await thread.view(_post(json.dumps({**body, **extra}).encode()))
    assert response.status_code == 200
    assert _frames(await _drain(response))[-1]["type"] == "RUN_FINISHED"


@_each_denial
async def test_a_denial_after_the_run_that_ran_the_call_finished_is_refused(
    denial: dict[str, Any],
) -> None:
    thread, runs = await _with_only_a_run_store()
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert thread.ran == ["old"]
    runs.logs.clear()

    await _refused(thread, *_POSTED, answers=[denial])

    assert runs.logs == ["second"]


@_each_denial
async def test_a_denial_after_the_run_that_ran_the_call_failed_is_refused(
    denial: dict[str, Any],
) -> None:
    thread, _ = await _with_only_a_run_store()
    thread.script = [None]
    frames = await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert (frames[-1]["type"], thread.ran) == ("RUN_ERROR", ["old"])

    await _refused(thread, *_POSTED, answers=[denial])


async def test_a_denial_of_a_call_whose_tool_failed_is_refused() -> None:
    thread, _ = await _with_only_a_run_store()
    thread.fails = "purge"
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert thread.ran == ["old"]

    await _refused(thread, *_POSTED, answers=[_CANCELLED])


async def test_a_denial_of_a_call_that_an_earlier_answer_ran_is_refused() -> None:
    thread, runs = await _with_only_a_run_store()
    thread.script = [[_TWICE]]
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    ran = {"id": "r-1", "role": "tool", "toolCallId": "c-purge", "content": "purged old"}
    asked = [*_POSTED, ran, _asks("c-logs", "purge", {"target": "logs"})]
    await thread.post("third", *asked, answers=[_answer("c-logs", approved=True)])
    assert thread.ran == ["old", "logs"]
    runs.logs.clear()

    await _refused(thread, *_POSTED, answers=[_CANCELLED])

    assert runs.logs == ["third", "second"]


async def test_a_call_whose_approved_run_timed_out_in_its_tool_can_still_be_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []

    async def purge(target: str) -> str:
        ran.append(target)
        move_the_clock_on(monkeypatch, 60)
        await asyncio.sleep(60)
        return "purged"

    tools = [Tool(lambda: "ok", name="look"), Tool(purge, requires_approval=True)]
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=60)
    thread, _ = await _with_only_a_run_store(toolsets=[FunctionToolset(tools)], config=config)
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    assert ran == ["old"]
    told = await StoredRunEvent.objects.aget(log__run_id="second", event__type="TOOL_CALL_RESULT")
    assert told.event["outcome"] == "interrupted"

    await _taken(thread, "third", *_POSTED, resume=[_CANCELLED])

    assert _exchange(thread.seen[-1])[-1] == _TOLD


async def test_a_denial_that_was_taken_can_be_sent_again() -> None:
    thread, runs = await _with_only_a_run_store()
    await _taken(thread, "second", *_POSTED, resume=[_CANCELLED])
    runs.logs.clear()

    await _taken(thread, "third", *_POSTED, resume=[_CANCELLED])

    assert runs.logs == ["second"]
    assert _exchange(thread.seen[-1])[-1] == _TOLD


async def test_a_run_of_another_thread_named_as_the_parent_shows_nothing() -> None:
    thread, runs = await _with_only_a_run_store()
    thread.script = [[_PURGE]]
    await _taken(thread, "other", _user("u1", "purge it"), threadId="t2")
    await _taken(thread, "elsewhere", *_POSTED, threadId="t2", resume=[_APPROVED])
    assert thread.ran == ["old"]
    typed = [*_POSTED, _user("u2", "what is in there?")]
    await _taken(thread, "second", *typed, parentRunId="elsewhere")
    runs.logs.clear()

    await _taken(thread, "third", *typed, resume=[_CANCELLED])

    assert (runs.logs, thread.ran) == (["second", "elsewhere"], ["old"])


async def test_a_run_that_names_itself_as_its_parent_is_read_once() -> None:
    thread, runs = await _with_only_a_run_store()
    typed = [*_POSTED, _user("u2", "what is in there?")]
    await _taken(thread, "second", *typed, parentRunId="second")
    runs.logs.clear()

    await _taken(thread, "third", *typed, resume=[_CANCELLED])

    assert (runs.logs, thread.ran) == (["second"], [])


async def test_a_denial_of_a_call_that_ran_is_taken_once_its_log_is_pruned() -> None:
    thread, _ = await _with_only_a_run_store()
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    await StoredRunEvent.objects.all().adelete()

    await _taken(thread, "third", *_POSTED, resume=[_CANCELLED])

    assert thread.ran == ["old"]


async def test_a_denial_of_a_call_that_ran_before_a_later_prompt_is_taken() -> None:
    thread, _ = await _with_only_a_run_store()
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    await _taken(thread, "third", *thread.row, _user("u2", "and the logs?"))

    await _taken(thread, "fourth", *_POSTED, resume=[_CANCELLED])

    assert thread.ran == ["old"]


async def test_a_request_that_denies_nothing_reads_no_log() -> None:
    thread, runs = await _with_only_a_run_store()
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    runs.logs.clear()

    await _taken(thread, "third", *thread.row, _user("u2", "and the logs?"))
    await _refused(thread, *_POSTED, answers=[_APPROVED])

    assert runs.logs == []


@pytest.mark.parametrize("mount", ["steps", "both"])
async def test_a_mount_with_a_step_store_reads_no_log_for_a_denial(mount: str) -> None:
    runs = _Reads()
    options = {} if mount == "steps" else {"run_store": runs}
    thread = await _thread(mount, _PURGE, **options)
    await thread.post("second", *_POSTED, answers=[_APPROVED])
    runs.logs.clear()

    await _refused(thread, *_POSTED, answers=[_CANCELLED])

    assert runs.logs == []
