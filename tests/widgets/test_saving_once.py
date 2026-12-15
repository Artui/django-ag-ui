from __future__ import annotations

import asyncio
import contextlib
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import ThreadSensitiveContext
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.test import RequestFactory
from django_spec_agents.widgets.compiler import compile_recipe
from django_spec_agents.widgets.save_widget import save_widget

from django_ag_ui.agent.fixed_window_throttle import FixedWindowThrottle
from django_ag_ui.widgets.save_key import SaveKey
from django_ag_ui.widgets.widget_request_error import WidgetRequestError
from tests.widgetapp.models import Widget
from tests.widgetapp.people import TOTAL, Compiler, asking, chat, person, read, send, serve

pytestmark = pytest.mark.django_db(transaction=True)
KEY = "3f0c-Save_1"
BINDS = {"/total": TOTAL}


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """What the cache takes for the time; a test moves ``now``."""
    held = SimpleNamespace(now=1_000_000.0)
    held.time = lambda: held.now
    for module in ("base", "locmem"):
        monkeypatch.setattr(f"django.core.cache.backends.{module}.time", held)
    return held


async def _save(server: Any, user: Any, *, at: str = "", **changed: Any) -> Any:
    """A snapshot's save under ``KEY``, which asks no model."""
    sent = asking(mode="snapshot", saveKey=KEY) | changed
    return await send(server, user, "post", "widgets/", sent, at=at)


async def _live(server: Any, user: Any, **changed: Any) -> Any:
    return await _save(server, user, mode="live", **changed)


async def _drawn(**options: Any) -> tuple[Any, Any]:
    """A mount whose chat drew a surface, and the person it drew it for."""
    ana, server = await person("ana"), serve(**options)
    await chat(server, ana)
    return server, ana


def _reason(response: Any) -> tuple[int, str]:
    return response.status_code, read(response, "error")["reason"]


async def test_a_save_sent_again_under_its_key_answers_the_first_widget() -> None:
    throttle = FixedWindowThrottle(max_runs=1, per_seconds=3600)
    compiler = Compiler(BINDS, BINDS)
    server, ana = await _drawn(compiler=compiler.model, mount={"throttle": throttle})

    first = await _live(server, ana)
    sent = dict(reversed((asking(mode="live", saveKey=KEY)).items()))
    second = await send(server, ana, "post", "widgets/", sent)

    assert (first.status_code, second.status_code) == (201, 200)
    assert read(first, "saved") == read(second, "saved")
    assert (await Widget.objects.acount(), compiler.asked) == (1, 1)


@pytest.mark.parametrize("keys", [(None, None), ("one", "two")])
async def test_two_saves_with_no_key_or_two_keys_make_two_widgets(keys: Any) -> None:
    server, ana = await _drawn()

    for key in keys:
        sent = asking(mode="snapshot") | ({} if key is None else {"saveKey": key})
        assert (await send(server, ana, "post", "widgets/", sent)).status_code == 201

    assert await Widget.objects.acount() == 2


@pytest.mark.parametrize("changed", [{"title": "Other"}, {"more": 1}, {"mode": None}])
async def test_a_repeat_with_another_body_is_a_409_that_says_so(changed: dict[str, Any]) -> None:
    server, ana = await _drawn(compiler=Compiler(BINDS, BINDS).model)
    sent = asking(mode="live", saveKey=KEY)
    assert (await send(server, ana, "post", "widgets/", sent)).status_code == 201

    other = {key: value for key, value in (sent | changed).items() if value is not None}
    response = await send(server, ana, "post", "widgets/", other)

    assert _reason(response) == (409, "body_changed")
    assert await Widget.objects.acount() == 1


async def test_the_two_bodies_that_python_holds_equal_are_not() -> None:
    server, ana = await _drawn()
    await _save(server, ana, more=1)

    assert _reason(await _save(server, ana, more=True)) == (409, "body_changed")


async def test_two_people_using_one_key_do_not_meet() -> None:
    server, ana = await _drawn()
    bob = await person("bob")
    await chat(server, bob, thread="t2", run="r2")

    answers = [await _save(server, ana), await _save(server, bob, threadId="t2")]

    assert [answer.status_code for answer in answers] == [201, 201]
    assert {w.owner_id async for w in Widget.objects.all()} == {ana.pk, bob.pk}


async def test_a_key_at_one_mount_is_another_at_a_second() -> None:
    server, ana = await _drawn()

    answers = [await _save(server, ana, at="one/"), await _save(serve(), ana, at="two/")]

    assert [answer.status_code for answer in answers] == [201, 201]


def _key(host: str = "one.test") -> SaveKey:
    """One request of the same person's, with the same key and body."""
    request = RequestFactory().post("/widgets/", SERVER_NAME=host)
    request.user = SimpleNamespace(pk=1)
    return SaveKey(request, asking(saveKey=KEY))


def _widget(number: str) -> Any:
    return SimpleNamespace(pk=number)


def test_a_key_at_one_host_is_another_at_a_second() -> None:
    assert _key().take(_widget) is None
    assert _key("two.test").take(_widget) is None


def test_a_save_that_died_lets_its_key_go_within_ten_minutes(clock: SimpleNamespace) -> None:
    assert _key().take(_widget) is None

    clock.now += 599
    with pytest.raises(WidgetRequestError, match="still running"):
        _key().take(_widget)
    clock.now += 2

    assert _key().take(_widget) is None


@pytest.mark.parametrize("ends", ["keep", "release"])
def test_a_save_past_its_ten_minutes_leaves_the_key_to_the_one_that_took_it(
    clock: SimpleNamespace, ends: str
) -> None:
    late, later = _key(), _key()
    late.take(_widget)
    clock.now += 601
    later.take(_widget)

    late.release() if ends == "release" else late.keep(_widget("late"))

    with pytest.raises(WidgetRequestError, match="still running"):
        _key().take(_widget)
    later.keep(_widget("later"))
    assert _key().take(_widget) == _widget("later")


def test_a_save_past_its_ten_minutes_never_overwrites_what_a_later_one_kept(
    clock: SimpleNamespace,
) -> None:
    late, later = _key(), _key()
    late.take(_widget)
    clock.now += 601
    later.take(_widget)
    later.keep(_widget("later"))

    late.keep(_widget("late"))

    assert _key().take(_widget) == _widget("later")


def test_a_save_past_its_ten_minutes_keeps_a_key_nobody_took(clock: SimpleNamespace) -> None:
    late = _key()
    late.take(_widget)
    clock.now += 601

    late.keep(_widget("late"))

    assert _key().take(_widget) == _widget("late")


async def test_a_visitor_who_is_not_signed_in_takes_no_key() -> None:
    response = await _save(serve(require_authenticated=False), AnonymousUser())

    assert (response.status_code, cache._cache) == (401, {})


@pytest.mark.parametrize("key", ["", "a b", "abc\n", "é", "x" * 129, 7, None, ["a"]])
async def test_a_key_of_another_form_is_refused_and_named(key: Any) -> None:
    server, ana = await _drawn()

    response = await _save(server, ana, saveKey=key)

    assert (response.status_code, read(response, "error")["field"]) == (400, "saveKey")


async def test_the_longest_key_is_taken_and_never_put_in_the_cache_as_sent() -> None:
    server, ana = await _drawn()
    key = "x" * 128

    assert (await _save(server, ana, saveKey=key)).status_code == 201

    assert cache._cache
    assert all(len(name) < 200 and key not in name for name in cache._cache)


async def test_two_saves_at_the_same_moment_make_one_widget() -> None:
    server, ana = await _drawn()

    answers = await asyncio.gather(_save(server, ana), _save(server, ana))

    made, held = sorted(answers, key=lambda answer: answer.status_code)
    assert (made.status_code, *_reason(held)) == (201, 409, "still_saving")
    assert await Widget.objects.acount() == 1


async def test_a_refused_save_gives_its_key_back() -> None:
    compiler = Compiler(RuntimeError("down"), BINDS)
    server, ana = await _drawn(compiler=compiler.model)

    refused, saved = await _live(server, ana), await _live(server, ana, title="Other")

    assert (refused.status_code, saved.status_code) == (503, 201)


async def test_a_key_is_kept_for_a_day_from_the_save(clock: SimpleNamespace) -> None:
    server, ana = await _drawn()
    await _save(server, ana)

    clock.now += 86_399
    kept = await _save(server, ana)
    clock.now += 2
    lapsed = await _save(server, ana)

    assert (kept.status_code, lapsed.status_code) == (200, 201)


async def test_a_key_whose_widget_is_gone_or_hidden_is_new_for_one_save() -> None:
    server, ana = await _drawn()
    bob = await person("bob")
    await _save(server, ana)

    await Widget.objects.all().adelete()
    answers = await asyncio.gather(_save(server, ana, title="B"), _save(server, ana, title="B"))
    again = await _save(server, ana, title="B")
    await Widget.objects.all().aupdate(owner=bob)
    hidden = await _save(server, ana)

    assert sorted(answer.status_code for answer in answers) == [201, 409]
    assert (again.status_code, hidden.status_code) == (200, 201)


@contextlib.asynccontextmanager
async def _request(own_thread: bool) -> Any:
    """As Django's ASGI handler runs a request, with a thread of its own, or without."""
    async with ThreadSensitiveContext() if own_thread else contextlib.nullcontext():
        yield


@pytest.mark.parametrize("own_thread", [True, False])
async def test_a_save_cancelled_while_it_compiles_leaves_no_widget_and_frees_its_key(
    monkeypatch: pytest.MonkeyPatch, own_thread: bool
) -> None:
    server, ana = await _drawn(compiler=Compiler(BINDS, BINDS, BINDS).model)
    compiling = asyncio.Event()

    async def first_never_ends(*args: Any, **kwargs: Any) -> Any:
        if compiling.is_set():
            return await compile_recipe(*args, **kwargs)
        compiling.set()
        await asyncio.Event().wait()

    async def request() -> None:
        async with _request(own_thread):
            await _live(server, ana)

    with monkeypatch.context() as patched:
        patched.setattr("django_ag_ui.widgets.widget_saver.compile_recipe", first_never_ends)
        saving = asyncio.create_task(request())
        await compiling.wait()
        during = [await _live(server, ana), await _live(server, ana, title="Other")]
        saving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await saving

    assert [_reason(answer) for answer in during] == [(409, "still_saving")] * 2
    assert not await Widget.objects.aexists()
    assert (await _live(server, ana)).status_code == 201


@pytest.mark.parametrize("own_thread", [True, False])
@pytest.mark.parametrize(("fails", "status"), [(False, 200), (True, 201)])
async def test_a_save_cancelled_while_it_writes_settles_its_key_by_how_the_write_ends(
    monkeypatch: pytest.MonkeyPatch, own_thread: bool, fails: bool, status: int
) -> None:
    server, ana = await _drawn()
    writing, finish = threading.Event(), threading.Event()

    def slow(*args: Any, **kwargs: Any) -> Widget:
        writing.set()
        assert finish.wait(5)
        if fails:
            raise RuntimeError("the database is down")
        return save_widget(*args, **kwargs)

    async def request() -> None:
        async with _request(own_thread):
            await _save(server, ana)

    with monkeypatch.context() as patched:
        patched.setattr("django_ag_ui.widgets.widget_saver.save_widget", slow)
        saving = asyncio.create_task(request())
        assert await asyncio.to_thread(writing.wait, 5)
        saving.cancel()
        await asyncio.sleep(0.05)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await saving

    repeat = await _save(server, ana)

    widget = await Widget.objects.aget()
    assert (repeat.status_code, read(repeat, "saved")["id"]) == (status, str(widget.pk))


async def test_a_save_cancelled_while_it_takes_its_key_frees_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, ana = await _drawn()
    taking, finish, take = threading.Event(), threading.Event(), SaveKey.take

    def slow(self: SaveKey, find: Any) -> Any:
        taken = take(self, find)
        taking.set()
        assert finish.wait(5)
        return taken

    with monkeypatch.context() as patched:
        patched.setattr(SaveKey, "take", slow)
        saving = asyncio.create_task(_save(server, ana))
        assert await asyncio.to_thread(taking.wait, 5)
        saving.cancel()
        await asyncio.sleep(0.05)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await saving

    assert (await _save(server, ana)).status_code == 201
    assert await Widget.objects.acount() == 1
