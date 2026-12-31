from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django_spec_agents.contrib.store.models import StoredSnapshot

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from tests.agent.test_a_killed_run_is_read_from_its_log import _STARTED, _Played, _saves_no_start
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _asked, _sliding, _thread
from tests.agent.test_queued_browser_start import _body, _Model, _post, _route, _server
from tests.agent.without_thread_copies import LOGS, without_thread_copies
from tests.agent.worker_queue import WorkerQueue

pytestmark = pytest.mark.django_db(transaction=True)

_STEPS = "r1-c1 =r1-c1 r1-c2 =r1-c2 A1"


@_STARTED
@pytest.mark.parametrize("keep", [1, 2])
@pytest.mark.parametrize("since", ["KILLED", ""], ids=["killed-runs", "a-saved-and-a-killed-run"])
@pytest.mark.parametrize(
    ("first", "edited", "whole", "left"),
    [
        pytest.param("u1 u2", "u1#", "u1# ", "u1# ", id="edited"),
        pytest.param(
            "u1 u2@",
            "u2# r0-c1?",
            "u1 u2# r0-c1 =r0-c1 ",
            "u1 r0-c1 =r0-c1 ",
            id="edited-ahead-of-an-answer",
        ),
    ],
)
async def test_a_prompt_edited_to_a_file_stays_or_is_left_out_of_every_later_run(
    first: str,
    edited: str,
    whole: str,
    left: str,
    since: str,
    keep: int,
    started: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not started:
        _saves_no_start(monkeypatch)
    played = _Played(keep=keep)
    await played.run("r0", None, first, "ask" if "?" in edited else "A0")
    await played.run("r1", "r0", edited, "note note A1 KILLED")
    await played.run("r2", "r1", "u3", f"A2 {since}".strip())
    await played.run("r3", "r2", "u4", "A3 KILLED")
    await played.run("r4", "r3", "u5", "A4")
    await played.run("r5", "r4", "u6", "Done")

    assert played.told() == f"{whole if started else left}{_STEPS} u3 A2 u4 A3 u5 A4 u6 Done"


@_STARTED
@pytest.mark.parametrize("since", ["KILLED", ""], ids=["killed-runs", "a-saved-and-a-killed-run"])
@pytest.mark.parametrize(
    ("first", "edited", "whole"),
    [("u1@ u2", "u1*!", "u1*!"), ("u1@ u2", "u1!", "u1!"), ("u1 u2@", "u2! u3", "u1 u2! u3")],
    ids=["reworded", "another-picture", "another-picture-ahead-of-a-prompt"],
)
async def test_an_edited_prompt_keeps_its_new_text_and_a_stored_file_in_every_later_run(
    first: str,
    edited: str,
    whole: str,
    since: str,
    started: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not started:
        _saves_no_start(monkeypatch)
    played = _Played(keep=1)
    await played.run("r0", None, first, "A0")
    await played.run("r1", "r0", edited, "note note A1 KILLED")
    await played.run("r2", "r1", "u4", f"A2 {since}".strip())
    await played.run("r3", "r2", "u5", "A3 KILLED")
    await played.run("r4", "r3", "u6", "Done")

    assert played.told() == f"{whole} {_STEPS} u4 A2 u5 A3 u6 Done"


@_STARTED
@pytest.mark.parametrize("keep", [2, 4])
async def test_a_file_put_for_an_answered_prompt_has_the_new_answer_even_if_no_store_holds_it(
    keep: int, started: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not started:
        _saves_no_start(monkeypatch)
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "note note A0")
    await played.run("r1", "r0", "u2", "A1")
    await played.run("r2", "r1", "u2#", "send draw A2 KILLED")
    await played.run("r3", "r2", "u3", "Done")

    before = "u1 r0-c1 =r0-c1 r0-c2 =r0-c2 A0" + " u2#" * started
    assert played.told() == f"{before} r2-c1 =r2-c1 +r2-c1 r2-c2 =r2-c2 A2 u3 Done"


@pytest.mark.parametrize("keep", [1, 2, 4])
@pytest.mark.parametrize("again", ["u3!", "u3#"], ids=["with-text", "alone"])
async def test_a_file_that_only_the_new_post_holds_is_stored(again: str, keep: int) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", f"u2 {again}", "note note A1 KILLED")
    await played.run("r2", "r1", f"{again} u4", "Done")

    assert played.told() == f"u1 A0 u2 {again} {_STEPS} u4 Done"


@pytest.mark.parametrize("last", ["A2 KILLED", "A2"])
async def test_a_prompt_edited_to_a_linked_file_alone_is_stored(last: str) -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u1 u2", "A0")
    await played.run("r1", "r0", "u2~", "note note A1 KILLED")
    await played.run("r2", "r1", "u3", last)
    await played.run("r3", "r2", "u4", "Done")

    assert played.told() == f"u1 u2~ {_STEPS} u3 A2 u4 Done"


@_STARTED
async def test_a_file_whose_run_lost_its_snapshots_is_left_out_only_if_the_thread_lacks_it(
    started: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not started:
        _saves_no_start(monkeypatch)
    played = _Played(keep=2)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2#", "note FAIL KILLED")
    await played.run("r2", "r1", "u3", "note note A2 KILLED")
    await StoredSnapshot.objects.filter(run_id="r1").adelete()
    await played.run("r3", "r2", "u4", "Done")

    before = "u1 A0" + " u2#" * started
    assert played.told() == f"{before} r1-c1 =r1-c1 u3 r2-c1 =r2-c1 r2-c2 =r2-c2 A2 u4 Done"


@pytest.mark.parametrize("keep", [1, 2, 4])
async def test_the_second_of_two_prompts_asked_again_leaves_the_first_as_it_was(keep: int) -> None:
    played = _Played(keep=keep)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2 u3", "note note A1 KILLED")
    await played.run("r2", "r1", "u3", "Done")

    assert played.told().startswith("u1 A0 u2 ")
    assert played.told().endswith(" u3 Done")
    assert played.told().count("u3") == 1


_IMAGE = {"type": "image", "source": {"type": "data", "value": "aGkK", "mimeType": "image/png"}}


async def _pictured(
    killed: tuple[str, ...], runs: list[tuple[str, str | None]], file: dict[str, Any] = _IMAGE
) -> Any:
    """Runs of a worker, whose second was sent a file alone."""
    thread = await _thread("queued-picture", _sliding())
    late = SimpleNamespace(enqueue=lambda *args, **options: queue.enqueue(*args, **options))
    server = _server(_Model(), late, **thread.options)
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    for name, source in runs:
        thread.begins(**({"killed": True} if name in killed else {"notes": []}))
        content = [file] if name == "m2" else name
        messages = [{"id": name, "role": "user", "content": content}]
        resumes = {"resume_from": source} if source else {}
        view = _route(server, "resume" if source else "endpoint")
        response = await view(_post(_body(name, messages=messages, tools=[])), **resumes)
        assert response.status_code == 200
        await queue.work()
    return _asked(thread)


@pytest.mark.parametrize("killed", [("m2",), ("m2", "m3")], ids=["one-kill", "two-kills"])
@LOGS
async def test_a_picture_alone_that_a_worker_was_sent_is_stored_from_its_log(
    killed: tuple[str, ...], copied: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not copied:
        without_thread_copies(monkeypatch)

    asked = await _pictured(killed, [("m1", None), ("m2", "m1"), ("m3", "m2"), ("m4", "m3")])

    picture = [("m2", [_IMAGE])] if copied or killed == ("m2",) else []
    assert asked == [("m1", "m1"), *picture, ("m3", "m3"), ("m4", "m4")]


@pytest.mark.parametrize("branched", [True, False], ids=["another-branch", "no-start-saved"])
@pytest.mark.parametrize(
    ("kind", "mime"),
    [
        ("image", "image/png"),
        ("document", "application/pdf"),
        ("audio", "audio/mpeg"),
        ("video", "video/mp4"),
    ],
)
async def test_a_file_alone_that_a_worker_was_sent_goes_with_a_copy_that_lacks_it(
    kind: str, mime: str, branched: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not branched:
        _saves_no_start(monkeypatch)
    branch = [("mb", "m1")] if branched else []
    file = {"type": kind, "source": {"type": "data", "value": "aGkK", "mimeType": mime}}

    asked = await _pictured(
        ("m2", "m3"), [("m1", None), ("m2", "m1"), ("m3", "m2"), *branch, ("m4", "m3")], file
    )

    assert asked == [("m1", "m1"), ("m3", "m3"), ("m4", "m4")]
