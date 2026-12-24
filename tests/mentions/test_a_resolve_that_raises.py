from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Sequence
from typing import Any, cast

import pytest
from django.contrib.auth.models import User
from django.test import RequestFactory

from django_ag_ui.mentions.resolve_from_source import resolve_from_source
from django_ag_ui.mentions.types.mention_ref import MentionRef
from tests.mentions.people import People, reference, said
from tests.mentions.test_mentions_reach_the_run import REFUSED, _told

_TOO_LARGE = "9" * 30


def _ref(id: str) -> MentionRef:
    return MentionRef(id=id, kind="person", label=id, text=f"@{id}")


def _users(asked: Sequence[MentionRef]) -> Any:
    return User.objects.filter(pk__in=[ref.id for ref in asked])


def _sync_users(request: Any, asked: Sequence[MentionRef]) -> Any:
    return {("person", str(user.pk)): user.username for user in _users(asked)}


async def _async_users(request: Any, asked: Sequence[MentionRef]) -> Any:
    return {("person", str(user.pk)): user.username async for user in _users(asked)}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("resolve", [_sync_users, _async_users], ids=["sync", "async"])
@pytest.mark.parametrize("bad", ["bob", _TOO_LARGE], ids=["a word", "too large"])
async def test_one_bad_id_is_refused_like_a_missing_one_and_the_rest_resolve(
    resolve: Any, bad: str
) -> None:
    ana = await User.objects.acreate(username="ana-silva")
    cleo = await User.objects.acreate(username="cleo-reyes")
    turn = said(
        "m1",
        reference(str(ana.pk), "@Ana"),
        reference(bad, "@Bad"),
        reference(str(cleo.pk), "@Cleo"),
        reference(str(cleo.pk + 1), "@Gone"),
    )

    told = await _told([turn], People().source(resolve=resolve))

    assert f"- @Ana (kind: person, id: {ana.pk}): ana-silva\n" in told
    assert f"- @Cleo (kind: person, id: {cleo.pk}): cleo-reyes\n" in told
    assert f"- {REFUSED}: @Bad\n" in told
    assert f"- {REFUSED}: @Gone\n" in told


async def test_a_source_that_always_raises_is_logged_once_and_resolves_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    asked: list[list[str]] = []

    def resolve(request: Any, refs: Any) -> Any:
        asked.append([ref.id for ref in refs])
        raise RuntimeError("the directory is down")

    turn = said("m1", reference("1", "@a"), reference("2", "@b"), reference("3", "@c"))
    with caplog.at_level(logging.ERROR, logger="django_ag_ui.mentions"):
        told = await _told([turn], People().source(resolve=resolve))

    assert told.count(REFUSED) == 3
    assert asked == [["1", "2", "3"], ["1"], ["2"], ["3"]]
    (record,) = caplog.records
    assert "'people'" in record.getMessage()
    assert record.exc_info is not None


@pytest.mark.parametrize(
    ("ids", "raises"),
    [(["1", "2"], False), (["1"], False), (["1"], True)],
    ids=["several succeed", "one succeeds", "one raises"],
)
async def test_a_source_that_succeeds_or_has_one_reference_is_called_once(
    ids: list[str], raises: bool
) -> None:
    calls: list[int] = []

    def resolve(request: Any, refs: Any) -> Any:
        calls.append(len(refs))
        if raises:
            raise RuntimeError("the directory is down")
        return {("person", ref.id): "Ana" for ref in refs}

    found = await resolve_from_source(
        People().source(resolve=resolve), [_ref(id) for id in ids], RequestFactory().get("/")
    )

    assert calls == [len(ids)]
    assert len(found) == (0 if raises else len(ids))


class _WaitsOnCall:
    """A ``resolve`` that raises until call ``wait_on``, which waits to be cancelled."""

    def __init__(self, wait_on: int, on_cancel: str = "cancel") -> None:
        self.wait_on = wait_on
        self.on_cancel = on_cancel
        self.calls = 0
        self.waiting = asyncio.Event()

    async def resolve(self, request: Any, refs: Any) -> Any:
        self.calls += 1
        if self.calls != self.wait_on:
            raise RuntimeError("the directory is down")
        self.waiting.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if self.on_cancel == "error":
                raise RuntimeError("the connection would not close") from None
            if self.on_cancel == "cancel":
                raise
        return {}


@pytest.mark.parametrize(
    ("wait_on", "on_cancel"),
    [(1, "cancel"), (1, "error"), (2, "cancel"), (2, "error"), (2, "answer")],
    ids=[
        "first call",
        "first call raising its own error",
        "retry",
        "retry raising its own error",
        "retry answering anyway",
    ],
)
async def test_a_cancel_ends_at_once_and_nothing_more_is_asked(
    wait_on: int, on_cancel: str
) -> None:
    waits = _WaitsOnCall(wait_on, on_cancel)
    refs = [_ref("1"), _ref("2"), _ref("3")]
    resolving = asyncio.ensure_future(
        resolve_from_source(People().source(resolve=waits.resolve), refs, RequestFactory().get("/"))
    )
    await asyncio.wait_for(waits.waiting.wait(), 3)

    resolving.cancel()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(resolving, 3)
    assert waits.calls == wait_on


async def test_a_cancel_swallowed_before_the_ask_does_not_stop_the_retries() -> None:
    def resolve(request: Any, refs: Any) -> Any:
        if len(refs) > 1:
            raise RuntimeError("one of these is malformed")
        return {("person", ref.id): "Ana" for ref in refs}

    async def after_a_swallowed_cancel() -> Any:
        cast("asyncio.Task[Any]", asyncio.current_task()).cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.sleep(0)
        return await resolve_from_source(
            People().source(resolve=resolve), [_ref("1"), _ref("2")], RequestFactory().get("/")
        )

    found = await asyncio.ensure_future(after_a_swallowed_cancel())

    assert list(found.values()) == ["Ana", "Ana"]


@pytest.mark.parametrize("raise_on", [1, 2], ids=["first call", "retry"])
async def test_a_cancelled_error_of_the_sources_own_is_not_swallowed(raise_on: int) -> None:
    calls: list[int] = []

    async def resolve(request: Any, refs: Any) -> Any:
        calls.append(len(refs))
        if len(calls) == raise_on:
            raise asyncio.CancelledError
        raise RuntimeError("the directory is down")

    with pytest.raises(asyncio.CancelledError):
        await resolve_from_source(
            People().source(resolve=resolve), [_ref("1"), _ref("2")], RequestFactory().get("/")
        )

    assert len(calls) == raise_on
