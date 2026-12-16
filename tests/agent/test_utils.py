from __future__ import annotations

import asyncio
import functools
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from django.http import HttpRequest
from django_spec_agents import IdentifierTooLongError
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.run_not_parked_error import RunNotParkedError
from django_spec_agents.persistence.types.run_claim import RunClaim
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus

from django_ag_ui.agent.utils import (
    RUN_ERROR_CODES,
    STREAM_END,
    claim_thread,
    discard_tasks,
    give_back,
    pump_in_lockstep,
    run_error_code,
)
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.forwarding_store import ForwardingStore


async def _chunks(*values: str) -> AsyncIterator[str]:
    for value in values:
        yield value


async def test_items_arrive_in_order_and_end_with_the_sentinel() -> None:
    out: asyncio.Queue[object] = asyncio.Queue(maxsize=1)
    pump = asyncio.ensure_future(pump_in_lockstep(_chunks("a", "b"), out))

    taken: list[object] = []
    while True:
        item = await out.get()
        taken.append(item)
        if item is STREAM_END:
            break
        out.task_done()

    await pump
    assert taken == ["a", "b", STREAM_END]


async def test_upstream_waits_for_task_done_before_producing_again() -> None:
    """Lockstep: a consumer that has not acknowledged item N never gets item N+1 produced."""
    produced: list[str] = []

    async def _counted() -> AsyncIterator[str]:
        for value in ("a", "b"):
            produced.append(value)
            yield value

    out: asyncio.Queue[object] = asyncio.Queue(maxsize=1)
    pump = asyncio.ensure_future(pump_in_lockstep(_counted(), out))

    assert await out.get() == "a"
    for _ in range(10):
        await asyncio.sleep(0)
    assert produced == ["a"]

    out.task_done()
    assert await out.get() == "b"
    assert produced == ["a", "b"]
    out.task_done()
    assert await out.get() is STREAM_END
    await pump


async def test_an_upstream_exception_is_queued_behind_the_items_it_followed() -> None:
    """Raised inside the pump it would surface as an unawaited task, out of order."""

    async def _raises() -> AsyncIterator[str]:
        yield "a"
        raise RuntimeError("upstream blew up")

    out: asyncio.Queue[object] = asyncio.Queue(maxsize=1)
    pump = asyncio.ensure_future(pump_in_lockstep(_raises(), out))

    assert await out.get() == "a"
    out.task_done()
    queued = await out.get()
    assert isinstance(queued, RuntimeError)
    assert str(queued) == "upstream blew up"
    await pump


async def test_a_cancelled_pump_still_closes_upstream() -> None:
    """The obligation a pump owes back."""
    closed = asyncio.Event()

    async def _closeable() -> AsyncIterator[str]:
        try:
            yield "a"
            await asyncio.Event().wait()
        finally:
            closed.set()

    out: asyncio.Queue[object] = asyncio.Queue(maxsize=1)
    pump = asyncio.ensure_future(pump_in_lockstep(_closeable(), out))

    assert await out.get() == "a"
    out.task_done()
    await asyncio.sleep(0)

    await discard_tasks(pump)
    assert closed.is_set()


async def test_discard_tasks_ignores_none_and_waits_for_what_it_cancels() -> None:
    async def _parked() -> None:
        await asyncio.Event().wait()

    task = asyncio.ensure_future(_parked())
    await asyncio.sleep(0)

    await discard_tasks(None, task, None)

    assert task.done()
    with pytest.raises(asyncio.CancelledError):
        task.result()


def test_the_run_error_codes_are_the_detached_failure_reasons_and_the_id_refusal() -> None:
    assert {"error", "timed_out", "interrupted", "identifier_too_long"} == RUN_ERROR_CODES


def test_a_run_error_code_is_read_off_the_exception_class() -> None:
    assert run_error_code(RuntimeError("x")) == "error"
    assert run_error_code(TimeoutError("x")) == "timed_out"
    assert run_error_code(IdentifierTooLongError("x")) == "identifier_too_long"


_LEASE = timedelta(minutes=5)


def _request() -> HttpRequest:
    return AuthedAsyncRequestFactory().get("/")


class _Plain:
    """A run store that knows neither ``release`` nor ``resumes=``; it notes what it was asked."""

    def __init__(self) -> None:
        self.claimed: list[dict[str, Any]] = []
        self.finished: list[RunOutcome] = []

    async def claim(self, thread_id: str, run_id: str, *, request: Any, lease: Any) -> RunClaim:
        self.claimed.append({"run_id": run_id})
        return RunClaim(claimed=True, active_run_id=run_id)

    async def finish(self, thread_id: str, run_id: str, outcome: RunOutcome, **_: Any) -> None:
        self.finished.append(outcome)


class _ResumesOnly(_Plain):
    async def claim(
        self, thread_id: str, run_id: str, *, request: Any, lease: Any, resumes: str | None = None
    ) -> RunClaim:
        self.claimed.append({"resumes": resumes})
        return RunClaim(claimed=True, active_run_id=run_id)


class _ReleasesButClaimsPlain(ForwardingStore):
    async def claim(self, thread_id: str, run_id: str, *, request: Any, lease: Any) -> RunClaim:
        return await self._inner.claim(thread_id, run_id, request=request, lease=lease)


@pytest.mark.django_db(transaction=True)
async def test_a_resume_through_a_forwarding_proxy_is_refused_when_nothing_is_parked() -> None:
    store = ForwardingStore(DefaultRunStore())

    with pytest.raises(RunNotParkedError):
        await claim_thread(store, "t1", "r2", request=_request(), lease=_LEASE, resumes="r1")


@pytest.mark.django_db(transaction=True)
async def test_a_proxy_that_claims_for_itself_is_handed_resumes_when_it_takes_keywords() -> None:
    store = ForwardingStore(DefaultRunStore())

    async def claim(*args: Any, **kwargs: Any) -> RunClaim:
        store.calls.append(("claim", kwargs))
        return RunClaim(claimed=True, active_run_id=args[1])

    store.claim = claim
    await claim_thread(store, "t1", "r2", request=_request(), lease=_LEASE, resumes="r1")

    assert store.calls[0][1]["resumes"] == "r1"


@pytest.mark.django_db(transaction=True)
async def test_a_proxy_whose_claim_takes_no_resumes_is_claimed_without_it() -> None:
    store = _ReleasesButClaimsPlain(DefaultRunStore())

    claim = await claim_thread(store, "t1", "r2", request=_request(), lease=_LEASE, resumes="r1")

    assert claim.claimed


class _Unreadable:
    """A ``claim`` whose signature cannot be read, as a type-only annotation is on Python 3.14."""

    def __init__(self, error: type[Exception]) -> None:
        self.error = error
        self.resumes: list[str | None] = []

    @property
    def __signature__(self) -> Any:
        raise self.error("HttpRequest")

    async def __call__(self, thread_id: str, run_id: str, **kwargs: Any) -> RunClaim:
        self.resumes.append(kwargs["resumes"])
        return RunClaim(claimed=True, active_run_id=run_id)


class _OwnRelease(_Plain):
    async def release(self, thread_id: str, run_id: str, **_: Any) -> None: ...


@pytest.mark.parametrize("error", [NameError, TypeError, ValueError])
@pytest.mark.parametrize("make", [_OwnRelease, lambda: ForwardingStore(_OwnRelease())])
async def test_a_claim_whose_signature_cannot_be_read_is_handed_resumes(
    make: Any, error: type[Exception]
) -> None:
    store = make()
    store.claim = _Unreadable(error)

    await claim_thread(store, "t1", "r2", request=_request(), lease=_LEASE, resumes="r1")

    assert store.claim.resumes == ["r1"]


@pytest.mark.parametrize("make", [_OwnRelease, lambda: ForwardingStore(_OwnRelease())])
async def test_a_wrapped_claim_is_judged_by_its_wrapper(make: Any) -> None:
    store, handed = make(), []

    @functools.wraps(_Plain.claim)
    async def claim(thread_id: str, run_id: str, *, resumes: Any = None, **_: Any) -> RunClaim:
        handed.append(resumes)
        return RunClaim(claimed=True, active_run_id=run_id)

    store.claim = claim
    await claim_thread(store, "t1", "r2", request=_request(), lease=_LEASE, resumes="r1")

    assert handed == ["r1"]


async def test_a_store_with_its_own_release_whose_claim_takes_no_resumes_fails_loudly() -> None:
    with pytest.raises(TypeError, match="resumes"):
        await claim_thread(
            _OwnRelease(), "t1", "r2", request=_request(), lease=_LEASE, resumes="r1"
        )


async def test_a_store_that_only_takes_resumes_is_claimed_without_it() -> None:
    store = _ResumesOnly()

    await claim_thread(store, "t1", "r2", request=_request(), lease=_LEASE, resumes="r1")

    assert store.claimed == [{"resumes": None}]


async def test_a_store_without_release_is_claimed_without_resumes() -> None:
    store = _Plain()

    await claim_thread(store, "t1", "r2", request=_request(), lease=_LEASE, resumes="r1")

    assert store.claimed == [{"run_id": "r2"}]


@pytest.mark.django_db(transaction=True)
async def test_a_claim_given_back_through_a_forwarding_proxy_is_released() -> None:
    inner = DefaultRunStore()
    store = ForwardingStore(inner)
    request = _request()
    await inner.claim("t1", "r1", request=request, lease=_LEASE)

    await give_back(store, "t1", "r1", request=request)

    assert await inner.get("t1", request=request) is None


@pytest.mark.django_db(transaction=True)
async def test_a_claim_given_back_to_a_store_that_cannot_release_is_recorded_failed() -> None:
    inner = DefaultRunStore()
    store = ForwardingStore(inner)
    store.release = None
    request = _request()
    await inner.claim("t1", "r1", request=request, lease=_LEASE)

    await give_back(store, "t1", "r1", request=request)

    state = await inner.get("t1", request=request)
    assert state is not None and state.status is ThreadRunStatus.FAILED


async def test_a_claim_given_back_to_a_store_without_release_is_finished_as_an_error() -> None:
    store = _Plain()

    await give_back(store, "t1", "r1", request=_request())

    assert store.finished == [RunOutcome.ERROR]


@pytest.mark.django_db(transaction=True)
async def test_a_store_taking_resumes_by_name_is_refused_a_resume_when_nothing_is_parked() -> None:
    with pytest.raises(RunNotParkedError):
        await claim_thread(
            DefaultRunStore(), "t1", "r2", request=_request(), lease=_LEASE, resumes="r1"
        )
