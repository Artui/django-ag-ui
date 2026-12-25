from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import FunctionToolset
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_a_resume_that_answers_a_browser_call import _asked_to_pick
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_kept_user_messages_are_stored_once import _PICKED
from tests.agent.test_queued_browser_start import _body as _queued_body
from tests.agent.test_queued_browser_start import _Model, _route, _server
from tests.agent.test_queued_browser_start import _post as _queued_post
from tests.agent.test_resumed_history_through_the_view import (
    _assert_no_id_twice,
    _body,
    _row,
    _user,
    _user_named,
)
from tests.agent.worker_queue import WorkerQueue

pytestmark = pytest.mark.django_db(transaction=True)

_FIRST = _user("u1", "paint it")
_ASKED = _user("u2", "which colour?")
_BLUE = {"id": "blue-1", "role": "tool", "toolCallId": "c-ask", "content": "blue"}


def _look() -> str:
    return "ok"


def _ask() -> str:
    raise CallDeferred(kind="question")


class _Asker:
    """A thread whose tool asks the person a question, on a connected or a queued mount."""

    def __init__(self, user: Any, mount: str) -> None:
        self.seen: list[list[ModelMessage]] = []
        self.calls: list[tuple[str, str]] = []
        self._store = _ThreadStore()
        options: dict[str, Any] = {
            "model": FunctionModel(stream_function=self._stream),
            "step_store": DefaultStepStore,
            "run_store": None if mount == "steps" else DefaultRunStore(),
            "conversation_store": self._store,
            "get_user": lambda _request: user,
            "toolsets": [FunctionToolset([_look, _ask])],
        }
        self._queue: WorkerQueue | None = None
        self._view = DjangoAGUIView(_registry(), **options)
        if mount == "queued":
            late = SimpleNamespace(enqueue=lambda *args, **given: queue.enqueue(*args, **given))
            self._server = _server(_Model(), late, **options)
            self._queue = queue = WorkerQueue(AGUIHeadlessRunner(self._server))

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self.calls:
            name, call_id = self.calls.pop(0)
            yield {0: DeltaToolCall(name, "{}", tool_call_id=call_id)}
        else:
            yield f"answer {len(self.seen)}"

    @property
    def row(self) -> list[dict[str, Any]]:
        return list(_row(self._store))

    async def post(self, run_id: str, *messages: Any, source: str | None = None) -> None:
        """Post ``messages`` and run them to their end."""
        resumes = {"resume_from": source} if source else {}
        if self._queue is None:
            answer = await self._view(_post(_body(list(messages), run_id=run_id)), **resumes)
            assert answer.status_code == 200, answer.content
            await _drain(answer)
            return
        body = _queued_body(run_id, messages=list(messages), tools=[])
        route = _route(self._server, "resume" if source else "endpoint")
        answer = await route(_queued_post(body), **resumes)
        assert answer.status_code == 200, answer.content
        await self._queue.work()


async def _asked(mount: str) -> _Asker:
    asker = _Asker(await _user_named("asker"), mount)
    asker.calls = [("_look", "c-look")]
    await asker.post("first", _FIRST)
    asker.calls = [("_ask", "c-ask")]
    await asker.post("second", _ASKED, source="first")
    turns = ["paint it", "call", "result", "answer 2", "which colour?", "call"]
    assert _said(asker.row) == turns
    return asker


_each_mount = pytest.mark.parametrize("mount", ["steps", "both", "queued"])


@_each_mount
async def test_an_answer_posted_with_its_prompt_is_stored_after_its_call(mount: str) -> None:
    asker = await _asked(mount)
    before = asker.row

    await asker.post("third", _ASKED, _BLUE, source="second")

    assert asker.row[: len(before)] == before
    assert _said(asker.row[len(before) :]) == ["result", "answer 4"]
    _assert_no_id_twice(asker.row)


@_each_mount
async def test_the_thread_such_an_answer_left_goes_on_with_a_new_prompt(mount: str) -> None:
    asker = await _asked(mount)
    await asker.post("third", _ASKED, _BLUE, source="second")

    await asker.post("fourth", *asker.row, _user("u4", "thanks"))

    assert _said(asker.row)[-5:] == ["call", "result", "answer 4", "thanks", "answer 5"]


@pytest.mark.parametrize(
    "posted", [[_FIRST, _BLUE], [_FIRST, _ASKED, _BLUE]], ids=["an-earlier-one", "every-one"]
)
async def test_each_prompt_posted_with_an_answer_stays_in_its_place(posted: list[Any]) -> None:
    asker = await _asked("steps")
    before = asker.row

    await asker.post("third", *posted, source="second")

    assert asker.row[: len(before)] == before
    assert _said(asker.row[len(before) :]) == ["result", "answer 4"]


async def test_a_prompt_edited_beside_an_answer_is_stored_in_its_place_as_edited() -> None:
    asker = await _asked("steps")
    before = asker.row

    await asker.post("third", _user("u2", "which shade?"), _BLUE, source="second")

    assert _said(asker.row) == [*_said(before[:4]), "which shade?", "call", "result", "answer 4"]
    _assert_no_id_twice(asker.row)


async def test_a_prompt_posted_with_an_answer_keeps_what_the_thread_stored_of_it() -> None:
    asker = _Asker(await _user_named("asker"), "steps")
    asker.calls = [("_ask", "c-ask")]
    await asker.post("first", {**_FIRST, "metadata": {"from": "phone"}})
    before = asker.row
    assert before[0]["metadata"] == {"from": "phone"}

    await asker.post("second", _FIRST, _BLUE, source="first")

    assert asker.row[: len(before)] == before


async def test_a_stored_prompt_posted_before_a_new_one_keeps_what_follows_it() -> None:
    asker = await _asked("steps")

    await asker.post("third", _FIRST, _user("u3", "never mind"), source="first")

    said = ["paint it", "call", "result", "answer 2", "never mind", "answer 4"]
    assert _said(asker.row) == said


_OLD = {**_BLUE, "id": "look-1", "toolCallId": "c-look"}


@_each_mount
@pytest.mark.parametrize(
    "posted",
    [[_ASKED], [_ASKED, _BLUE], [_BLUE, _ASKED], [_ASKED, _OLD]],
    ids=["alone", "before-its-answer", "after-its-answer", "before-an-older-result"],
)
async def test_a_prompt_asked_again_still_cuts_the_thread_at_it(
    mount: str, posted: list[Any]
) -> None:
    asker = await _asked(mount)
    before = asker.row
    await asker.post("third", _BLUE, source="second")

    await asker.post("fourth", *posted, source="third")

    assert asker.row[:4] == before[:4]
    assert _said(asker.row[4:]) == ["which colour?", "answer 5"]


@_each_mount
async def test_an_answer_posted_before_its_prompt_goes_with_the_call_it_cuts(mount: str) -> None:
    asker = await _asked(mount)
    before = asker.row

    await asker.post("third", _BLUE, _ASKED, source="second")

    assert asker.row[:4] == before[:4]
    assert _said(asker.row[4:]) == ["which colour?", "answer 4"]


async def test_a_new_prompt_under_the_id_of_a_stored_answer_is_stored() -> None:
    asker = await _asked("steps")
    await asker.post("third", _BLUE, source="second")

    await asker.post("fourth", _user("blue-1", "thanks"), source="third")

    assert _said(asker.row)[-2:] == ["thanks", "answer 5"]


async def test_an_answer_under_the_id_of_a_stored_prompt_is_stored() -> None:
    asker = await _asked("steps")

    posted = [{**_BLUE, "id": "u1"}, _user("u3", "a light one")]
    await asker.post("third", *posted, source="second")

    assert _said(asker.row)[-3:] == ["result", "a light one", "answer 4"]


@_each_mount
async def test_an_answer_posted_twice_with_its_prompt_leaves_a_thread_that_goes_on(
    mount: str,
) -> None:
    asker = await _asked(mount)
    await asker.post("third", _ASKED, _BLUE, source="second")
    await asker.post("fourth", _ASKED, _BLUE, source="third")

    await asker.post("fifth", *asker.row, _user("u5", "thanks"))

    assert _said(asker.row)[-4:] == ["which colour?", "answer 5", "thanks", "answer 6"]


async def test_an_old_answer_whose_call_was_only_compacted_away_stays_stored() -> None:
    thread = await _asked_to_pick(keep_user_messages=False)
    await thread.post([_PICKED], "fourth", source="third")
    await thread.turn("fifth", source="fourth", calls=2)
    await thread.turn("sixth", source="fifth")
    before = thread.row
    asked = next(message for message in reversed(before) if message["role"] == "user")

    await thread.post([_PICKED, asked], "seventh", source="sixth")

    assert "picked" not in str(thread.seen[-1])
    assert thread.row[:-1] == before[:-1]
