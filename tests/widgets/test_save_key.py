from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from django.core.cache import cache
from django.test import RequestFactory

from django_ag_ui.widgets.save_key import SaveKey
from django_ag_ui.widgets.widget_request_error import WidgetRequestError
from tests.widgetapp.models import Widget
from tests.widgetapp.people import asking, chat, person, send, serve

KEY = "3f0c-Save_1"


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


@pytest.mark.django_db(transaction=True)
async def test_a_save_cancelled_while_it_takes_its_key_frees_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, server = await person("ana"), serve()
    await chat(server, ana)
    sent = asking(mode="snapshot", saveKey=KEY)
    taking, finish, take = threading.Event(), threading.Event(), SaveKey.take

    def slow(self: SaveKey, find: Any) -> Any:
        taken = take(self, find)
        taking.set()
        assert finish.wait(5)
        return taken

    with monkeypatch.context() as patched:
        patched.setattr(SaveKey, "take", slow)
        saving = asyncio.create_task(send(server, ana, "post", "widgets/", sent))
        assert await asyncio.to_thread(taking.wait, 5)
        saving.cancel()
        await asyncio.sleep(0.05)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await saving

    assert (await send(server, ana, "post", "widgets/", sent)).status_code == 201
    assert await Widget.objects.acount() == 1
