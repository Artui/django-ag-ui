from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRunLog

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.is_compacted import is_compacted
from tests.agent.saved_by_an_older_release import saved_by_an_older_release
from tests.agent.test_a_note_of_a_run_killed_before_its_save import _shape
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import (
    _INLINE,
    _LINKED,
    _LOSING,
    _asked,
    _copying,
    _sliding,
    _summarizing,
    _Thread,
    _thread,
)
from tests.agent.test_a_resume_keeps_the_stored_turns import _said
from tests.agent.test_queued_browser_start import _body as _queued_body
from tests.agent.test_queued_browser_start import _Model, _route, _server
from tests.agent.test_queued_browser_start import _post as _queued_post
from tests.agent.test_resumed_history_through_the_view import _user, _user_named
from tests.agent.worker_queue import WorkerQueue

pytestmark = pytest.mark.django_db(transaction=True)

# At 1 the compaction leaves the prompt out of the killed run's history, at 3 it keeps it.
_KEPT = {"lost": 1, "kept": 3, "too-short-to-compact": 50, "no-strategy": None}
_KEEPS = pytest.mark.parametrize("keep", _KEPT.values(), ids=_KEPT)
# With no strategy the thread is the same whichever is named, so that case runs under one.
_COMPACTIONS = pytest.mark.parametrize(
    ("strategy", "keep"),
    [
        pytest.param(strategy, keep, id=f"{strategy.__name__}-{name}")
        for name, keep in _KEPT.items()
        for strategy in (_sliding, _summarizing, _copying)
        if keep is not None or strategy is _sliding
    ],
)


async def _two_turns(name: str, strategy: Any = _sliding, keep: int | None = 1) -> _Thread:
    options = {"capabilities": []} if keep is None else {}
    thread = await _thread(name, strategy(keep or 1), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    return thread


async def _sent_again(
    content: Any, strategy: Any = _sliding, keep: int | None = 1
) -> list[_Thread]:
    """Two threads whose third run was sent ``m2`` again, one of which was killed in it."""
    threads = []
    for killed in (False, True):
        thread = await _two_turns(f"editor-{killed}", strategy, keep)
        posted = [{**_user("m2", ""), "content": content}]
        await thread.turn("m3", source="m2", posted=posted, killed=killed)
        await thread.turn("m4", source="m3", notes=[])
        threads.append(thread)
    return threads


@_COMPACTIONS
async def test_a_stored_prompt_edited_in_a_killed_run_is_stored_as_a_saved_run_stores_it(
    strategy: Any, keep: int | None
) -> None:
    saved, killed = await _sent_again("m2 edited", strategy, keep)

    assert _asked(killed) == [("m1", "m1"), ("m2", "m2 edited"), ("m4", "m4")]
    assert "Answer 2." not in _said(killed.row)
    assert [call["id"] for m in killed.row for call in m.get("toolCalls") or ()] == ["c1"]
    assert _shape(killed.row) == _shape(saved.row)


@_COMPACTIONS
async def test_a_stored_prompt_sent_again_unchanged_to_a_killed_run_is_stored_once(
    strategy: Any, keep: int | None
) -> None:
    _, killed = await _sent_again("m2", strategy, keep)

    assert _asked(killed) == [("m1", "m1"), ("m2", "m2"), ("m4", "m4")]
    assert _said(killed.row)[:3] == ["m1", "Answer 1.", "m2"]


@_KEEPS
async def test_an_edit_of_the_first_prompt_replaces_the_whole_thread(keep: int | None) -> None:
    thread = await _two_turns("restarter", keep=keep)
    await thread.turn("m3", source="m2", posted=[_user("m1", "m1 edited")], killed=True)

    await thread.turn("m4", source="m3", notes=[])

    assert _asked(thread) == [("m1", "m1 edited"), ("m4", "m4")]
    assert "Answer 1." not in _said(thread.row)


@_COMPACTIONS
async def test_an_edit_two_killed_runs_back_is_stored_before_their_steps(
    strategy: Any, keep: int | None
) -> None:
    thread = await _two_turns("unlucky", strategy, keep)
    await thread.turn("m3", source="m2", posted=[_user("m2", "m2 edited")], killed=True)
    await thread.turn("m4", source="m3", killed=True)

    await thread.turn("m5", source="m4", notes=[])

    names = [("m1", "m1"), ("m2", "m2 edited"), ("m4", "m4"), ("m5", "m5")]
    assert _asked(thread) == names
    assert "Answer 2." not in _said(thread.row)


@_KEEPS
async def test_a_prompt_edited_in_two_killed_runs_is_stored_with_the_last_text(
    keep: int | None,
) -> None:
    thread = await _two_turns("rewriter", keep=keep)
    await thread.turn("m3", source="m2", posted=[_user("m2", "once")], killed=True)
    await thread.turn("m4", source="m2", posted=[_user("m2", "twice")], killed=True)

    await thread.turn("m5", source="m4", notes=[])

    assert _asked(thread) == [("m1", "m1"), ("m2", "twice"), ("m5", "m5")]


@_KEEPS
async def test_a_prompt_that_was_never_stored_is_stored_with_its_last_text(
    keep: int | None,
) -> None:
    thread = await _two_turns("newcomer", keep=keep)
    await thread.turn("m3", "once", source="m2", killed=True)
    await thread.turn("m4", source="m3", posted=[_user("m3", "twice")], killed=True)

    await thread.turn("m5", source="m4", notes=[])

    assert _asked(thread) == [("m1", "m1"), ("m2", "m2"), ("m3", "twice"), ("m5", "m5")]


async def test_an_edit_that_the_resume_sends_again_is_stored_as_the_resume_sent_it() -> None:
    thread = await _two_turns("retrier", keep=50)
    await thread.turn("m3", source="m2", posted=[_user("m2", "once")], killed=True)

    await thread.turn("m4", source="m3", posted=[_user("m2", "twice")], notes=[])

    assert _asked(thread) == [("m1", "m1"), ("m2", "twice")]
    assert _said(thread.row) == ["m1", "Answer 1.", "twice", "Answer 5."]


@_KEEPS
async def test_an_edit_posted_after_a_new_prompt_is_stored_after_it(keep: int | None) -> None:
    thread = await _two_turns("adder", keep=keep)
    posted = [_user("m2b", "first"), _user("m2", "m2 edited")]
    await thread.turn("m3", source="m2", posted=posted, killed=True)

    await thread.turn("m4", source="m3", notes=[])

    assert [text for _, text in _asked(thread)] == ["m1", "first", "m2 edited", "m4"]


async def test_an_edit_with_a_linked_file_is_stored_with_it() -> None:
    saved, killed = await _sent_again(_LINKED)

    assert _asked(killed) == _asked(saved)
    assert _asked(killed)[1] == ("m2", _LINKED)


async def test_an_edit_the_history_holds_keeps_the_file_the_log_lacks() -> None:
    saved, killed = await _sent_again(_INLINE, keep=3)

    assert _asked(killed) == _asked(saved)
    assert _asked(killed)[1] == ("m2", _INLINE)


async def test_an_edit_a_compaction_shortened_is_stored_whole() -> None:
    text = "a long question " * 10

    def shortens(keep: int) -> Any:
        return replace(_copying(keep), keep_user_messages_max_chars=60)

    saved, killed = await _sent_again(text, shortens)

    assert text not in str(killed.seen[-1])
    assert _asked(killed) == _asked(saved)
    assert _asked(killed)[1] == ("m2", text)


@_LOSING
async def test_an_edit_a_worker_ran_is_stored_too(strategy: Any) -> None:
    thread = await _thread("queued-editor", strategy())
    late = SimpleNamespace(enqueue=lambda *args, **options: queue.enqueue(*args, **options))
    server = _server(_Model(), late, **thread.options)
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    for name, source, posted, script in [
        ("m1", None, _user("m1", "m1"), {"notes": []}),
        ("m2", "m1", _user("m2", "m2"), {"notes": []}),
        ("m3", "m2", {**_user("m2", ""), "content": _INLINE}, {"killed": True}),
        ("m4", "m3", _user("m4", "m4"), {"notes": []}),
    ]:
        thread.begins(**script)
        request = _queued_post(_queued_body(name, messages=[posted], tools=[]))
        resumes = {"resume_from": source} if source else {}
        response = await _route(server, "resume" if source else "endpoint")(request, **resumes)
        assert response.status_code == 200
        await queue.work()

    assert _asked(thread) == [("m1", "m1"), ("m2", _INLINE), ("m4", "m4")]
    assert "Answer 2." not in _said(thread.row)


@_KEEPS
@pytest.mark.parametrize("mount", ["steps-alone", "anonymous", "pruned"])
async def test_a_mount_with_no_log_of_the_run_stores_the_edit_its_steps_still_hold(
    mount: str, keep: int | None
) -> None:
    options: dict[str, Any] = {} if mount == "pruned" else {"run_store": None}
    if mount == "anonymous":
        keeper = SimpleNamespace(user=await _user_named("keeper"))
        options = {
            "get_user": lambda _request: AnonymousUser(),
            "require_authenticated": False,
            "step_store": lambda _request: DefaultStepStore(keeper),
        }
    if keep is None:
        options["capabilities"] = []
    thread = await _thread("unlogged", _sliding(keep or 1), **options)
    await thread.turn("m1", notes=[])
    await thread.turn("m2", source="m1", notes=[])
    await thread.turn("m3", source="m2", posted=[_user("m2", "m2 edited")], killed=True)
    await StoredRunLog.objects.filter(run_id="m3").adelete()

    await thread.turn("m4", source="m3", notes=[])

    # Where a compaction dropped the edited prompt, no copy of it is left anywhere.
    held = "m2" if keep == 1 else "m2 edited"
    assert _asked(thread) == [("m1", "m1"), ("m2", held), ("m4", "m4")]
    assert ("Answer 2." in _said(thread.row)) is (keep == 1)


@pytest.mark.parametrize("then", ["nothing", "a-prompt", "no-prompt"])
async def test_a_thread_already_stored_with_the_old_text_is_not_changed(then: str) -> None:
    thread = await _two_turns("damaged", keep=None)
    fails = then == "no-prompt"
    await thread.turn("m3", source="m2", posted=[_user("m2", "m2 edited")], fails=fails)
    source = "m3"
    if then != "nothing":
        source, posted = "m4", [] if fails else [_user("m4", "m4")]
        await thread.turn("m4", source="m3", posted=posted, notes=[])
    # As a release before this one stored it.
    held = [{**m, "content": "m2"} if m["id"] == "m2" else m for m in thread.row]
    thread.store.rows["t1"] = replace(thread.store.rows["t1"], messages=held)
    await saved_by_an_older_release()

    await thread.turn("m5", source=source, notes=[])

    assert thread.row[: len(held)] == held
    assert _asked(thread)[-1] == ("m5", "m5")


async def test_a_resume_reads_no_log_where_the_thread_holds_the_prompt_as_it_was_sent() -> None:
    thread = await _thread("counted", _sliding(1))
    await thread.turn("m1", notes=[(), ()])
    await thread.turn("m2", source="m1", notes=[])

    await thread.turn("m3", source="m2", notes=[])

    assert is_compacted(thread.seen[-1])
    assert thread.runs.reads == []
