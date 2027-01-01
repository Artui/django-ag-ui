from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.types.run_end_reason import RunEndReason
from django_spec_agents.persistence.types.run_outcome import RunOutcome

from django_ag_ui import AnswersServer
from django_ag_ui.agent import run_owner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.answers import test_answers_server as own
from tests.answers import test_shared_answers as shared
from tests.answers.test_answers_server import (
    _drain,
    _drain_rest,
    _Model,
    _Refuse,
    _request,
    _route,
    _started,
)
from tests.answers.test_shared_answers import _follow, _get, _post, _settled, _skill


class _HeldFinish(DefaultRunStore):
    """Holds the record of a run's end until ``release`` is set, as a slow database would."""

    def __init__(self) -> None:
        super().__init__()
        self.finishing, self.release = asyncio.Event(), asyncio.Event()

    async def finish(self, thread_id: str, run_id: str, outcome: RunOutcome, **kwargs: Any) -> bool:
        self.finishing.set()
        await self.release.wait()
        return await super().finish(thread_id, run_id, outcome, **kwargs)


class _LostLastWrite(DefaultRunStore):
    """Fails to log a run's last event once ``lose`` is set, so the run ends as an error."""

    def __init__(self) -> None:
        super().__init__()
        self.writing, self.lose = asyncio.Event(), asyncio.Event()

    async def append(
        self, run_id: str, events: Sequence[Any], *, request: HttpRequest
    ) -> int | None:
        if events[-1]["type"] == "RUN_FINISHED":
            self.writing.set()
            await self.lose.wait()
            raise RuntimeError("the database is gone")
        return await super().append(run_id, events, request=request)


def _server(model: _Model, kind: str = "own", **kwargs: Any) -> AnswersServer:
    if kind == "own":
        return own._server(model, **kwargs)
    return shared._server(model, _skill(can_regenerate=lambda request: True), **kwargs)


async def _cancel(server: AnswersServer, user: int = 1, subject: str = "42") -> tuple[int, Any]:
    request = _request("POST", "/answers/explain/cancel/", user, {"subject": subject})
    response = await _route(server, "answer_cancel")(request, skill="explain", cancel=True)
    return response.status_code, json.loads(response.content)


def _text(chunk: Any) -> str:
    return chunk if isinstance(chunk, str) else chunk.decode()


def _end(body: str) -> dict[str, Any]:
    """The stream's last event, without the run's ids, its time and its token usage."""
    last = [line for line in body.splitlines() if line.startswith("data:")][-1]
    event = json.loads(last.removeprefix("data:"))
    return {k: v for k, v in event.items() if k not in ("threadId", "runId", "timestamp", "usage")}


async def _regenerated(server: AnswersServer, model: _Model) -> dict[str, Any]:
    """A stored first answer, with the model held for the regenerate that follows."""
    await _drain(await _post(server))
    first = await _settled(server)
    model.release.clear()
    return first


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["own", "shared"])
@pytest.mark.parametrize("regenerate", [False, True])
async def test_a_detached_answer_is_stored_after_its_reader_leaves(
    kind: str, regenerate: bool
) -> None:
    model = _Model(hold=True)
    server = _server(model, kind, detach=True)
    if regenerate:
        model.release.set()
        await _regenerated(server, model)
    stream = await _started(await _post(server, regenerate=regenerate))

    await stream.aclose()
    left = json.loads((await _get(server)).content)
    model.release.set()
    settled = await _settled(server)

    assert (left["status"], left["generated_at"]) == ("running", None)
    assert (settled["status"], settled["run_id"]) == ("done", left["run_id"])
    assert settled["text"] == f"answer {len(model.calls)}"
    assert settled["generated_at"] is not None


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["own", "shared"])
async def test_an_answer_that_does_not_detach_is_cancelled_when_its_reader_leaves(
    kind: str,
) -> None:
    model = _Model(hold=True)
    server = _server(model, kind)
    stream = await _started(await _post(server))

    await stream.aclose()

    assert (await _settled(server))["status"] == 404
    assert "answer_cancel" not in server.routes()


@pytest.mark.parametrize("timeout", [None, 60])
def test_detach_needs_a_run_timeout(timeout: float | None) -> None:
    config = build_ag_ui_config(run_timeout_seconds=timeout)
    if timeout is not None:
        assert "answer_cancel" in _server(_Model(), detach=True, config=config).routes()
        return
    with pytest.raises(ImproperlyConfigured, match="needs RUN_TIMEOUT_SECONDS"):
        _server(_Model(), detach=True, config=config)
    _server(_Model(), config=config)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["own", "shared"])
async def test_a_cancel_ends_a_detached_run_and_keeps_the_previous_answer(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_owner, "_WATCH_SECONDS", 0.01)  # how often a cancel is looked for
    model = _Model()
    server = _server(model, kind, detach=True)
    first = await _regenerated(server, model)
    stream = await _started(await _post(server, regenerate=True))
    await stream.aclose()

    answered = await _cancel(server)
    kept = await _settled(server)

    assert answered == (202, {"thread_id": first["thread_id"], "cancel_requested": True})
    assert kept == first
    assert (await _cancel(server))[0] == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("live", [True, False])
@pytest.mark.parametrize("kind", ["own", "shared"])
async def test_a_cancelled_answers_stream_ends_with_the_cancelled_outcome(
    kind: str, live: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_owner, "_WATCH_SECONDS", 0.01)  # how often a cancel is looked for
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300, live_reattach=live)
    server = _server(_Model(hold=True), kind, detach=True, config=config)
    started = await _started(await _post(server))
    followed = await _follow(server, Accept="text/event-stream")

    assert (await _cancel(server))[0] == 202
    rest = "".join([_text(chunk) async for chunk in started])
    alongside = await asyncio.wait_for(_drain(followed), timeout=10)
    assert (await _settled(server))["status"] == 404
    replayed = await _drain(await _follow(server, Accept="text/event-stream"))

    for body in (rest, alongside, replayed):
        assert _end(body) == {"type": "RUN_FINISHED", "outcome": {"type": "cancelled"}}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["own", "shared"])
async def test_an_answer_past_its_timeout_ends_with_the_cancelled_outcome(kind: str) -> None:
    config = build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=0.2)
    server = _server(_Model(hold=True), kind, config=config)

    posted = await asyncio.wait_for(_drain(await _post(server)), timeout=10)
    replayed = await _drain(await _follow(server, Accept="text/event-stream"))

    for body in (posted, replayed):
        assert _end(body) == {"type": "RUN_FINISHED", "outcome": {"type": "cancelled"}}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["own", "shared"])
async def test_a_finished_answers_stream_ends_with_the_success_outcome(kind: str) -> None:
    server = _server(_Model(), kind, detach=True)

    posted = await _drain(await _post(server))
    replayed = await _drain(await _follow(server, Accept="text/event-stream"))

    for body in (posted, replayed):
        assert _end(body) == {"type": "RUN_FINISHED", "outcome": {"type": "success"}}


@pytest.mark.django_db(transaction=True)
async def test_a_run_that_completes_before_it_sees_a_cancel_stores_its_answer() -> None:
    model = _Model()
    server = _server(model, detach=True)
    await _regenerated(server, model)
    stream = await _started(await _post(server, regenerate=True))
    await stream.aclose()

    answered = await _cancel(server)
    model.release.set()

    assert answered[0] == 202
    assert (await _settled(server))["text"] == "answer 2"


@pytest.mark.parametrize("store", [DjangoSessionConversationStore, NullConversationStore])
def test_detach_needs_a_store_that_keeps_the_answer(store: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="keeps an answer after its request"):
        _server(_Model(), detach=True, conversation_store=store())
    _server(_Model(), conversation_store=store())


@pytest.mark.django_db(transaction=True)
async def test_a_cancel_asks_the_subject_and_only_its_own_owner() -> None:
    model, subjects = _Model(hold=True), own._Subjects()
    server = own._server(model, subjects, detach=True)
    stream = await _started(await _post(server))

    others = await _cancel(server, user=2)
    unseen = await _cancel(server, subject="7")
    subjects.refused = True
    refused = await _cancel(server)
    subjects.refused = False
    model.release.set()
    await _drain_rest(stream)

    assert others[0] == 404
    assert "no run in progress" in others[1]["error"]
    assert unseen == refused == (404, {"error": "no such answer"})
    assert (await _settled(server))["status"] == "done"


@pytest.mark.django_db(transaction=True)
async def test_only_whom_can_regenerate_admits_cancels_a_shared_answer() -> None:
    model = _Model(hold=True)
    skill = _skill(can_regenerate=lambda request: request.user.pk == 2)
    server = shared._server(model, skill, detach=True)
    stream = await _started(await _post(server))

    starter, admitted = await _cancel(server, user=1), await _cancel(server, user=2)
    model.release.set()
    await _drain_rest(stream)

    assert starter == (403, {"error": "cancel is not allowed"})
    assert admitted[0] == 202


@pytest.mark.django_db(transaction=True)
async def test_a_shared_skill_without_can_regenerate_refuses_every_cancel() -> None:
    model = _Model(hold=True)
    server = shared._server(model, detach=True)
    stream = await _started(await _post(server))

    answered = await _cancel(server)
    model.release.set()
    await _drain_rest(stream)

    assert answered[0] == 403
    assert (await _settled(server))["status"] == "done"


@pytest.mark.django_db(transaction=True)
async def test_a_person_cancels_their_own_answer_whatever_can_regenerate_says() -> None:
    model = _Model(hold=True)
    skill = _skill(shared_subject=None, can_regenerate=lambda request: False)
    server = shared._server(model, skill, detach=True)
    stream = await _started(await _post(server))

    answered = await _cancel(server)
    model.release.set()
    await _drain_rest(stream)

    assert answered[0] == 202


@pytest.mark.django_db(transaction=True)
async def test_the_cancel_route_takes_a_post_with_a_subject_and_is_never_throttled() -> None:
    server = _server(_Model(), detach=True, throttle=_Refuse())
    route = _route(server, "answer_cancel")
    got = _request("GET", "/answers/explain/cancel/?subject=42")
    bare = _request("POST", "/answers/explain/cancel/", body={})
    unknown = _request("POST", "/answers/other/cancel/", body={"subject": "42"})

    refused = await route(got, skill="explain", cancel=True)

    assert (refused.status_code, refused["Allow"]) == (405, "POST")
    assert (await route(bare, skill="explain", cancel=True)).status_code == 400
    assert (await route(unknown, skill="other", cancel=True)).status_code == 404
    assert (await _cancel(server))[0] == 404


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["own", "shared"])
@pytest.mark.parametrize("regenerate", [False, True])
async def test_an_answer_is_done_once_stored_while_its_run_is_still_ending(
    kind: str, regenerate: bool
) -> None:
    model, runs = _Model(), _HeldFinish()
    starts: list[str] = []

    def before_run(request: HttpRequest, skill: Any, key: str, run_id: str) -> None:
        starts.append(run_id)

    server = _server(model, kind, run_store=runs, before_run=before_run)
    if regenerate:
        runs.release.set()
        await _regenerated(server, model)
        runs.finishing.clear()
        runs.release.clear()
        model.release.set()
    started = await _post(server, regenerate=regenerate)
    asked = len(starts)
    draining = asyncio.ensure_future(_drain(started))
    await asyncio.wait_for(runs.finishing.wait(), timeout=10)

    response = await _get(server)
    plain, again = await _post(server), await _post(server, regenerate=True)
    runs.release.set()
    await asyncio.wait_for(draining, timeout=10)

    body = json.loads(response.content)
    assert (body["status"], body["text"]) == ("done", f"answer {len(model.calls)}")
    assert body["generated_at"] is not None
    assert (plain.status_code, json.loads(plain.content)) == (200, body)
    assert again.status_code == 409
    assert json.loads(again.content)["error"] == "the answer is being generated"
    assert len(starts) == asked
    assert await _settled(server) == body


@pytest.mark.django_db(transaction=True)
async def test_a_get_sent_when_a_followed_answers_response_closes_is_done() -> None:
    model, runs = _Model(hold=True), _HeldFinish()
    server = _server(model, run_store=runs)
    draining = asyncio.ensure_future(_drain(await _post(server)))
    followed = await _follow(server, Accept="text/event-stream")
    model.release.set()
    assert "RUN_FINISHED" in await asyncio.wait_for(_drain(followed), timeout=10)

    body = json.loads((await _get(server)).content)
    runs.release.set()
    await asyncio.wait_for(draining, timeout=10)

    assert (body["status"], body["degraded"]) == ("done", False)
    assert body["generated_at"] is not None


@pytest.mark.django_db(transaction=True)
async def test_a_run_that_stored_its_answer_is_past_cancelling() -> None:
    runs = _HeldFinish()
    server = _server(_Model(), run_store=runs, detach=True)
    draining = asyncio.ensure_future(_drain(await _post(server)))
    await asyncio.wait_for(runs.finishing.wait(), timeout=10)

    answered = await _cancel(server)
    runs.release.set()
    await asyncio.wait_for(draining, timeout=10)

    assert answered[0] == 404
    assert (await _settled(server))["status"] == "done"


@pytest.mark.django_db(transaction=True)
async def test_an_answer_that_was_done_stays_done_when_its_run_ends_badly() -> None:
    runs = _LostLastWrite()
    server = _server(_Model(), run_store=runs)
    draining = asyncio.ensure_future(_drain(await _post(server)))
    await asyncio.wait_for(runs.writing.wait(), timeout=10)

    before = json.loads((await _get(server)).content)
    runs.lose.set()
    await asyncio.wait_for(draining, timeout=10)
    after = await _settled(server)

    state = await runs.get(before["thread_id"], request=_request("GET", "/"))
    assert state is not None and state.reason is RunEndReason.ERROR
    assert (before["status"], before["text"]) == ("done", "answer 1")
    assert after == before
