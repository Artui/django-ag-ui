from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from ag_ui.core import BaseEvent, Event
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.conversation import Conversation
from pydantic import TypeAdapter
from pydantic_ai.models.test import TestModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from tests.agent.test_events_view import _drain, _factory, _route, _server
from tests.agent.test_replay_against_client import (
    _sse,
    _verify,
    pytestmark,  # noqa: F401 - the same need for node and `npm ci`
)

_CASES = json.loads((Path(__file__).parent.parent / "fixtures" / "replay_cases.json").read_text())
_EVENTS = TypeAdapter(list[Event])
# The charts the server never had, which no replay can bring back.
_NEVER_SENT = {"j": ["c1"]}


class _CutShort:
    """A run store whose first read of a log lacks its last entries, as mid-run."""

    def __init__(self, inner: Any, lacks: int) -> None:
        self._inner = inner
        self._lacks = lacks

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def read(self, run_id: str, **kwargs: Any) -> Any:
        read = await self._inner.read(run_id, **kwargs)
        lacks, self._lacks = self._lacks, 0
        return read[: len(read) - lacks]


async def _saved(messages: list[dict[str, Any]], request: Any) -> None:
    store = DefaultConversationStore()
    await store.save(Conversation(thread_id="t1", messages=messages), request=request)


async def _ran(
    server: AGUIServer,
    run: list[dict[str, Any]],
    before: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> str:
    """What a run posted with ``before`` streamed, its events the ones in ``run``."""

    async def recorded(*_: Any, **__: Any) -> AsyncIterator[BaseEvent]:
        for event in _EVENTS.validate_python(run):
            yield event

    body = {"threadId": "t1", "runId": "r1", "state": {}, "tools": [], "context": []}
    posted = [m for m in before if m["role"] != "activity"]
    body |= {"messages": posted, "forwardedProps": {"detach": True}}
    request = _factory().post("/agent/", data=json.dumps(body), content_type="application/json")
    with monkeypatch.context() as patched:
        patched.setattr(OutcomeAGUIAdapter, "transform_stream", recorded)
        return await _drain(await _route(server, "endpoint")(request))


async def _replayed(run_store: Any, after: int) -> str:
    server = _server(TestModel(), run_store)
    request = _factory().get(
        f"/agent/threads/t1/events/?after={after}", headers={"Accept": "text/event-stream"}
    )
    return await _drain(await _route(server, "thread_events")(request, thread_id="t1"))


async def through_the_view(
    case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    run, before, lacks = case["run"], case["held"], case.get("row_lacks", ())
    request, run_store = _factory().get("/"), DefaultRunStore()
    # The client posts, and so the server saves, each answer beside the call it answers.
    ends = [run[0], run[-1]]
    asis = {"type": "MESSAGES_SNAPSHOT", "messages": before}
    repaired = {"repaired": {"streams": [_sse([ends[0], asis, ends[1]])]}}
    posted = _verify(repaired, tmp_path)["results"]["repaired"]["messages"]
    row = [m for m in posted if m["id"] not in lacks]
    if row:
        await _saved(row, request)
    streamed = await _ran(_server(TestModel(), run_store), run, posted, monkeypatch)
    live = {"live": {"streams": [streamed], "messages": before}}
    held = _verify(live, tmp_path)["results"]["live"]
    if not held["ok"]:
        return {"live": None, "error": held["error"]}
    cases: dict[str, Any] = {}
    for name in ("unsaved", "saved"):
        if name == "saved":
            row = [m for m in held["messages"] if m["id"] not in lacks]
            await _saved(row, request)
        replays = [await _replayed(run_store, after) for after in range(len(run) + 1)]
        lacking = range(len(run) - 1, -1, -1) if name == "unsaved" else ()
        mid = [await _replayed(_CutShort(run_store, left), 0) for left in lacking]
        for client, holds in (("empty", []), ("fresh", before), ("row", row)):
            found = [*enumerate(replays), *((f"mid-{i}", r) for i, r in enumerate(mid, 1))]
            for i, replay in found:
                cases[f"{name}-{client}-{i}"] = {"streams": [replay], "messages": holds}
        for k in range(1, len(run) + 1):
            found = [*enumerate(replays[:k]), *((f"mid-{k}", r) for r in mid[k - 1 : k])]
            for i, replay in found:
                seen = {"streams": [_sse(run[:k]), replay], "messages": before}
                cases[f"{name}-saw-{k}-{i}"] = seen
    results = _verify_once(cases, tmp_path)
    return {
        "live": held["messages"],
        "points": len(cases),
        "refused": {name: r["error"] for name, r in results.items() if not r["ok"]},
        "held": {name: r["messages"] for name, r in results.items() if r["ok"]},
    }


def _verify_once(cases: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    """The verdicts on ``cases``, those with the same streams and messages judged once."""
    names = {name: json.dumps(case) for name, case in cases.items()}
    unique = {text: str(i) for i, text in enumerate(dict.fromkeys(names.values()))}
    results = _verify({i: json.loads(text) for text, i in unique.items()}, tmp_path)["results"]
    return {name: results[unique[text]] for name, text in names.items()}


def wrong(found: dict[str, Any], never_sent: list[str] | None = None) -> list[str]:
    due = [m for m in found["live"] if m["id"] not in (never_sent or [])]
    return [name for name, held in found["held"].items() if held not in (due, found["live"])]


_ROW_LACKS_A_THOUGHT = ("answer-row", "thought-drawn-over")


@pytest.mark.parametrize("shape", _CASES)
@pytest.mark.django_db(transaction=True)
async def test_a_client_that_rejoins_a_run_holds_what_the_run_showed(
    shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = await through_the_view(_CASES[shape], tmp_path, monkeypatch)

    amiss = [*wrong(found, _NEVER_SENT.get(shape)), *found["refused"]]
    # One snapshot cannot place a thought a client lacks: it goes after what the client holds.
    excused = "-row-" if shape in _ROW_LACKS_A_THOUGHT else None
    assert [name for name in amiss if excused is None or excused not in name] == []


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_rejoins_shows_a_view_whose_row_lacks_the_thought_before_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = {"id": "k1", "type": "function", "function": {"name": "draw", "arguments": "{}"}}
    before = [
        {"id": "u0", "role": "user", "content": "draw it"},
        {"id": "g1", "role": "reasoning", "content": "hm"},
        {"id": "a1", "role": "assistant", "toolCalls": [call]},
        {"id": "r1", "role": "tool", "toolCallId": "k1", "content": "drew it"},
        {"id": "x1", "role": "activity", "activityType": "chart", "content": {"points": [1]}},
        {"id": "u1", "role": "user", "content": "go on"},
    ]
    run = [
        {"type": "RUN_STARTED", "threadId": "t1", "runId": "r1"},
        {"type": "TEXT_MESSAGE_START", "messageId": "m1", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m1", "delta": "done"},
        {"type": "TEXT_MESSAGE_END", "messageId": "m1"},
        {"type": "RUN_FINISHED", "threadId": "t1", "runId": "r1"},
    ]

    found = await through_the_view(
        {"run": run, "held": before, "row_lacks": ("g1",)}, tmp_path, monkeypatch
    )

    assert found["refused"] == {}
    assert [name for name in wrong(found) if "-row-" not in name] == []
