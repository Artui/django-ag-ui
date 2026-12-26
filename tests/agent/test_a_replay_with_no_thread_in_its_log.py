from __future__ import annotations

import json
from collections.abc import AsyncIterator
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredRunEvent
from pydantic_ai import ToolReturn
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from tests.agent.test_a_replay_starts_where_the_run_did import (
    _CASES,
    _EVENTS,
    _ran,
    _replayed,
    _saved,
    pytestmark,  # noqa: F401 - the same need for node and `npm ci`
)
from tests.agent.test_a_run_logs_the_thread_it_began_on import _RefusesTheCopy
from tests.agent.test_events_view import _drain, _factory, _route, _server, _settled
from tests.agent.test_replay_against_client import (
    _asking,
    _chart_row,
    _closed,
    _draw,
    _event,
    _opened,
    _plain,
    _reply,
    _result_row,
    _verify,
)
from tests.stored_messages import load_messages

# The limits the docs name: an answer the run gave again moves, and the text it added to is lost.
_OUT_OF_ORDER_OR_SHORT = ("j", "added-text")
_MORE = {"id": "u9", "role": "user", "content": "more"}


def _shown(streams: list[str], messages: list[dict[str, Any]], tmp_path: Path) -> Any:
    """What the published client holds after ``streams``, which it has to accept."""
    case = {"case": {"streams": streams, "messages": messages}}
    result = _verify(case, tmp_path)["results"]["case"]
    assert result["ok"], result.get("error")
    return result["messages"]


def _ids(messages: list[dict[str, Any]]) -> list[str]:
    return [m["id"] for m in messages]


async def _drew(
    case: dict[str, Any], run_store: DefaultRunStore, tmp_path: Path, patch: pytest.MonkeyPatch
) -> list[dict[str, Any]]:
    """The messages a client holds once it watched the run of ``case``."""
    before = case["held"]
    await _saved(before, _factory().get("/"))
    streamed = await _ran(_server(TestModel(), run_store), case["run"], before, patch)
    return _shown([streamed], before, tmp_path)


async def _unavailable(_messages: Any, _info: Any) -> AsyncIterator[str]:
    raise RuntimeError("the model is down")
    yield ""


async def _went_on(model: Any, posted: list[dict[str, Any]]) -> None:
    """A turn of the thread at a mount with the same conversations and no run store."""
    body = {"threadId": "t1", "runId": "r2", "state": {}, "tools": [], "context": []}
    data = json.dumps({**body, "messages": posted, "forwardedProps": {}})
    request = _factory().post("/other/", data=data, content_type="application/json")
    response = await _route(_server(model), "endpoint")(request)
    assert response.status_code == 200, response.content
    await _drain(response)
    state = await DefaultRunStore().get("t1", request=request)
    assert state is not None
    assert state.last_run_id == "r1"


@pytest.mark.parametrize("run_store", [DefaultRunStore, _RefusesTheCopy], ids=["kept", "refused"])
@pytest.mark.parametrize("shape", ["c", "f"])
@pytest.mark.django_db(transaction=True)
async def test_a_turn_another_mount_stored_leaves_each_message_once_as_the_client_had_it(
    shape: str, run_store: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = run_store()
    held, before = (
        await _drew(_CASES[shape], store, tmp_path, monkeypatch),
        _ids(_CASES[shape]["held"]),
    )
    await _went_on(TestModel(), [*held, _MORE])

    shown = _shown([await _replayed(store, 0)], [], tmp_path)

    due = {m["id"]: m for m in [*await load_messages("t1"), *held]}
    assert len(due) == len(held) + 2
    assert {m["id"]: m for m in shown} == due
    assert len(shown) == len(due)
    # A limit the docs name: the later turn comes before what the run did.
    ids, before = _ids(shown), _ids(_CASES[shape]["held"])
    assert ids.index("u9") < min(ids.index(m["id"]) for m in held if m["id"] not in before)


@pytest.mark.parametrize("shape", ["c", "f"])
@pytest.mark.django_db(transaction=True)
async def test_a_drawing_another_mounts_failed_run_stored_replays_where_the_run_drew_it(
    shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _RefusesTheCopy()
    held = await _drew(_CASES[shape], store, tmp_path, monkeypatch)
    await _went_on(FunctionModel(stream_function=_unavailable), held)

    assert _shown([await _replayed(store, 0)], [], tmp_path) == held


_U0, _A0 = {"id": "u0", "role": "user", "content": "q"}, _asking("a0", "k0")
_SAID = {"id": "a0", "role": "assistant", "content": "hi"}
_U1 = {"id": "u1", "role": "user", "content": "now"}
_A1 = {"id": "a1", "role": "assistant", "content": "so"}
_U2 = {"id": "u2", "role": "user", "content": "mid"}
_ANSWERED = [_U0, _A0, _result_row("r0", "k0")]
_PATCH = {"activityType": "chart", "patch": [{"op": "add", "path": "/p/-", "value": 9}]}
_S1: dict[str, Any] = {"subagentRunId": "s1"}
_STARTED = {"type": "SUBAGENT_STARTED", "name": "x", **_S1}
_ENDED = {"type": "SUBAGENT_FINISHED", **_S1}


def _called(call_id: str, parent: str, **more: Any) -> list[dict[str, Any]]:
    """A call opened in ``parent``, closed and answered."""
    start = _opened(call_id, parentMessageId=parent, **more)
    return [start, _closed(call_id, **more), _reply(f"{call_id}-r", call_id, **more)]


# Each run draws over the message its call named, and the client posts that drawing back.
_POSTED_BACK = {
    "over the new prompt": ([_U0, _SAID, _U1], [*_called("k2", "u1"), _draw("u1", 1)]),
    "then patched": (
        [_U0, _SAID, _U1],
        [*_called("k1", "a0")[:2], _draw("a0", 2), _event("ACTIVITY_DELTA", "a0", **_PATCH)],
    ),
    "then drawn again without replacing": (
        [_U0, _SAID, _U1],
        [*_called("k1", "a0")[:2], _draw("a0", 1), _draw("a0", 2, replace=False)],
    ),
    "over a drawing": (
        [*_ANSWERED, _chart_row("e0"), _U1],
        [*_called("k2", "a0"), *_called("k1", "e0"), _draw("m1", 3), _draw("e0", 1)],
    ),
    "over an earlier prompt, once an earlier call was answered": (
        [_U0, _A0, _U1],
        [*_called("k1", "u1"), _reply("k0-r", "k0"), _draw("u1", 1)],
    ),
    "over an earlier prompt, its call asked again": (
        [_U0, _SAID, _U1],
        [*_called("k1", "u0"), _draw("u0", 1), *_called("k1", "u0")[:2]],
    ),
    "over a subagent's parent": (
        [_U0, {**_SAID, **_S1}, _U1],
        [
            _STARTED,
            *_called("k1", "a0", **_S1),
            _draw("a0", 2),
            _ENDED,
        ],
    ),
    "drawn before it is called": (
        [_U0, _SAID, _U1],
        [_draw("a0", 1), *_called("k1", "a0"), _draw("a0", 2)],
    ),
    "over two messages, one answer landing early": (
        [*_ANSWERED, _U1],
        [_draw("u2", 1), *_called("k0", "u1"), _draw("u1", 2)],
    ),
    "over the new prompt, past an earlier answer": (
        [_U0, _SAID, _U1],
        [*_called("k1", "a0"), _draw("u2", 3), _draw("u1", 2)],
    ),
    "over an earlier prompt, past an earlier answer": (
        [_U0, _SAID, _U2, _A1, _U1],
        [
            *_called("k1", "a0"),
            _event("TEXT_MESSAGE_START", "m1", role="assistant"),
            _event("TEXT_MESSAGE_CONTENT", "m1", delta="t"),
            _event("TEXT_MESSAGE_END", "m1"),
            *_called("k2", "u2")[:2],
            _draw("u2", 3),
        ],
    ),
    "over one prompt, an earlier call asked again from another": (
        [*_ANSWERED, _U2, _U1],
        [
            *_called("k1", "u0"),
            _draw("u2", 2, replace=False),
            _draw("u0", 1),
            *_called("k0", "u2"),
        ],
    ),
    "over an earlier prompt a subagent's call named": (
        [_U0, _U2, _A1, _U1],
        [
            _STARTED,
            _opened("k1", parentMessageId="u2", **_S1),
            _draw("u2", 2),
            _closed("k1", **_S1),
            *_called("k1", "u2", **_S1),
            _ENDED,
        ],
    ),
    "over an earlier prompt before a subagent's call names it": (
        [_U0, _SAID, _U2],
        [_STARTED, _draw("u2", 3), *_called("k1", "u2", **_S1), _ENDED],
    ),
    "over a drawing, then called from again": (
        [*_ANSWERED, _chart_row("e0"), _U1],
        [
            _draw("u2", 1),
            *_called("k1", "e0")[:1],
            _draw("e0", 2),
            *_called("k1", "e0")[1:],
            *_called("k0", "e0"),
        ],
    ),
    "added onto a drawing": (
        [_U0, _chart_row("a0"), _U1],
        [*_called("k1", "a0"), *_called("k1", "a0")[:2], _draw("a0", 1, replace=False)],
    ),
}


_AGAIN = ("then patched", "then drawn again without replacing")


@pytest.mark.parametrize(
    ("shape", "later"),
    [*product(_POSTED_BACK, ("next", "fails")), *product(_AGAIN, ("again",))],
)
@pytest.mark.django_db(transaction=True)
async def test_a_drawing_posted_back_to_another_mount_is_no_message_twice(
    shape: str, later: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, events = _POSTED_BACK[shape]
    store = _RefusesTheCopy()
    case = {"held": before, "run": _plain(*events)}
    held = await _drew(case, store, tmp_path, monkeypatch)
    prompts = [at for at, message in enumerate(held, 1) if message["role"] == "user"]
    posts = {"next": [*held, _MORE], "again": held[: prompts[-1]], "fails": held}
    model = FunctionModel(stream_function=_unavailable) if later == "fails" else TestModel()
    await _went_on(model, posts[later])

    shown = _shown([await _replayed(store, 0)], [], tmp_path)

    due = {m["id"]: m for m in [*await load_messages("t1"), *held]}
    assert {m["id"]: m for m in shown} == due
    assert len(shown) == len(due)
    assert later != "fails" or shown == held


@pytest.mark.django_db(transaction=True)
async def test_a_later_turn_of_another_mount_can_cost_the_replay_a_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, events = _POSTED_BACK["over a drawing"]
    store = DefaultRunStore()
    held = await _drew({"held": before, "run": _plain(*events)}, store, tmp_path, monkeypatch)
    prompt = _ids(held).index("u1")
    assert "k1" in _ids(held)[prompt:]

    await _went_on(TestModel(), held[: prompt + 1])

    assert "k1" not in _ids(_shown([await _replayed(store, 0)], [], tmp_path))


@pytest.mark.django_db(transaction=True)
async def test_a_refused_copy_keeps_the_call_made_from_a_drawing_the_run_drew_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _RefusesTheCopy()
    run = _plain(*_called("k1", "e0"), _draw("e0", 1))
    held = await _drew(
        {"held": [_U0, _chart_row("e0"), _U1], "run": run}, store, tmp_path, monkeypatch
    )

    assert _ids(held) == ["u0", "e0", "u1", "k1", "k1-r"]
    assert _shown([await _replayed(store, 0)], [], tmp_path) == held


@pytest.mark.django_db(transaction=True)
async def test_a_refused_copy_of_a_saved_run_keeps_the_earlier_text_the_run_drew_over(
    tmp_path: Path,
) -> None:
    tools, events = FunctionToolset(), [*_called("k2", "a0"), _draw("a0", 2)]

    @tools.tool_plain
    def emit() -> ToolReturn:
        """Send these events."""
        return ToolReturn(return_value="ok", metadata=_EVENTS.validate_python(events))

    async def calls_then_speaks(messages: list[Any], _info: Any) -> AsyncIterator[Any]:
        called = any(isinstance(part, ToolReturnPart) for m in messages for part in m.parts)
        yield "done" if called else {0: DeltaToolCall(name="emit", json_args="{}")}

    store, before = _RefusesTheCopy(), [_U0, _SAID, _U1]
    server = _server(FunctionModel(stream_function=calls_then_speaks), store, toolsets=[tools])
    body = {"threadId": "t1", "runId": "r1", "state": {}, "tools": [], "context": []}
    data = json.dumps({**body, "messages": before, "forwardedProps": {}})
    request = _factory().post("/agent/", data=data, content_type="application/json")
    held = _shown([await _drain(await _route(server, "endpoint")(request))], before, tmp_path)
    await _settled(store, request)

    assert _ids(held)[:4] == ["u0", "a0", "k2-r", "u1"]
    assert _SAID in await load_messages("t1")
    assert _shown([await _replayed(store, 0)], [], tmp_path) == held


@pytest.mark.parametrize("shape", _CASES)
@pytest.mark.django_db(transaction=True)
async def test_a_log_an_older_release_wrote_replays_from_the_stored_thread(
    shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = DefaultRunStore()
    held = await _drew(_CASES[shape], store, tmp_path, monkeypatch)

    @sync_to_async
    def as_an_older_release_wrote_it() -> int:
        copies = [e.pk for e in StoredRunEvent.objects.all() if ThreadBeforeRun.is_entry(e.event)]
        return StoredRunEvent.objects.filter(pk__in=copies).delete()[0]

    assert await as_an_older_release_wrote_it() == 1

    shown = _shown([await _replayed(store, 0)], [], tmp_path)
    assert sorted(_ids(shown)) == sorted(_ids(held))
    assert (shown == held) is (shape not in _OUT_OF_ORDER_OR_SHORT)
