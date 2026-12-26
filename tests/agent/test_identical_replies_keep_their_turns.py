from __future__ import annotations

import asyncio
import json
from base64 import b64encode
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.thread_run_status import ThreadRunStatus
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.messages import BinaryContent, ModelRequest, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import (
    _body,
    _contents,
    _row,
    _user,
    _user_named,
    _view,
)


def _answering(*answers: str) -> FunctionModel:
    left = list(answers)

    async def stream(messages: Any, info: Any) -> Any:
        yield left.pop(0)

    return FunctionModel(stream_function=stream)


async def _turn(view: Any, name: str, run: str, *, source: str | None, thread: str = "t1") -> str:
    body = _body([_user(f"u-{run}", name)], run_id=run, thread_id=thread)
    options = {} if source is None else {"resume_from": source}
    return await _drain(await view(_post(body), **options))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("answers", [("a", "b", "c", "d", "e"), ("a", "same", "c", "same", "e")])
async def test_resuming_past_a_branch_keeps_every_turn_of_the_resumed_run(answers: Any) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("brancher"), store, _answering(*answers))
    await _turn(view, "one", "r1", source=None)
    await _turn(view, "two", "r2", source="r1")
    await _turn(view, "three", "r3", source="r2")
    await _turn(view, "branch", "r4", source="r1")
    await _turn(view, "four", "r5", source="r3")

    assert [p for p in _contents(_row(store), "user") if p != "branch"] == [
        "one",
        "two",
        "three",
        "four",
    ]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("answers", [("a", "b", "c", "d"), ("a", "same", "same", "d")])
async def test_a_fork_into_a_new_thread_holds_the_forked_runs_own_prompts(answers: Any) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("two-tabs"), store, _answering(*answers))
    await _turn(view, "one", "r1", source=None)
    seen = [dict(m) for m in _row(store)]
    for run, prompt in (("r2", "first tab"), ("r3", "second tab")):
        sent = [*seen, _user(f"u-{run}", prompt)]
        await _drain(await view(_post(_body(sent, run_id=run))))
    await _turn(view, "next", "r4", source="r2", thread="t2")

    assert _contents(_row(store, "t2"), "user") == ["one", "first tab", "next"]


class _FoldsHistoryIntoAPrompt(AbstractCapability[Any]):
    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        if len(request_context.messages) > 3:
            folded = [ModelRequest(parts=[UserPromptPart("All of it so far, in short.")])]
            request_context.messages = folded
            ctx.messages[:] = folded
        return request_context


@pytest.mark.django_db(transaction=True)
async def test_a_host_that_folds_history_into_a_prompt_keeps_the_stored_thread() -> None:
    store = _ThreadStore()
    user = await _user_named("folder")
    view = DjangoAGUIView(
        _registry(),
        model=_answering("a", "b", "c", "d"),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        capabilities=[_FoldsHistoryIntoAPrompt()],
    )
    for run, prompt in enumerate(("one", "two", "three", "four")):
        await _turn(view, prompt, f"r{run}", source=f"r{run - 1}" if run else None)

    assert _contents(_row(store), "user") == ["one", "two", "three", "four"]
    assert _contents(_row(store), "assistant") == ["a", "b", "c", "d"]


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_renames_its_messages_keeps_the_image_it_sent() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("sender"), store, _answering("a", "b", "c"))
    source = {"type": "data", "value": "aGk=", "mimeType": "image/png"}
    said = [{"type": "text", "text": "what is this"}, {"type": "image", "source": source}]
    sent = [{"id": "u-r1", "role": "user", "content": said}]
    await _drain(await view(_post(_body(sent, run_id="r1"))))
    renamed = [{**message, "id": f"{message['id']}-again"} for message in _row(store)]
    await _drain(await view(_post(_body([*renamed, _user("u-r2", "next")], run_id="r2"))))
    await _turn(view, "more", "r3", source="r1")

    assert [part["type"] for part in _row(store)[0]["content"]] == ["text", "image"]


@pytest.mark.django_db(transaction=True)
async def test_an_image_sent_after_a_steered_turn_stays_in_the_thread() -> None:
    async def stream(messages: Any, info: Any) -> Any:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="note", json_args="{}", tool_call_id="c1")}
        else:
            yield f"answer {len(messages)}"

    toolset = FunctionToolset()

    @toolset.tool
    def note(ctx: RunContext[Any]) -> str:
        ctx.enqueue("and be quick")
        return "noted"

    store, user = _ThreadStore(), await _user_named("steered")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        toolsets=[toolset],
    )
    await _turn(view, "one", "r1", source=None)
    source = {"type": "data", "value": "aGk=", "mimeType": "image/png"}
    image = {"id": "u-r2", "role": "user", "content": [{"type": "image", "source": source}]}
    await _drain(await view(_post(_body([*_row(store), image], run_id="r2"))))
    await _turn(view, "three", "r3", source="r2")

    assert [m["id"] for m in _row(store) if m["role"] == "user"] == ["u-r1", "u-r2", "u-r3"]


_PNG, _OTHER_PNG = "aGkK", "Ym9v"
_PDF = b"%PDF-1.4 read by the server"


def _image(value: str = _PNG) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "data", "value": value, "mimeType": "image/png"}}


_LINKED = {
    "type": "image",
    "source": {"type": "url", "value": "https://example.com/a.png", "mimeType": "image/png"},
}


def _captioned(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text}, _image()]


def _scripted(user: Any, store: _ThreadStore, steps: Any, **options: Any) -> DjangoAGUIView:
    """A view whose model streams ``steps`` in turn: a text, or the tool calls of one response."""
    return DjangoAGUIView(
        _registry(),
        model=_answering(*steps),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        **options,
    )


async def _say(
    view: Any, run: str, content: Any, source: str | None = None, *, seen: Any = (), **into: str
) -> None:
    """Post one prompt as ``u-<run>``, after ``seen`` and resuming ``source`` when given."""
    message = {"id": f"u-{run}", "role": "user", "content": content}
    body = _body([*seen, message], run_id=run, **into)
    options = {} if source is None else {"resume_from": source}
    assert "RUN_ERROR" not in await _drain(await view(_post(body), **options))


def _users(row: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    return [(message["id"], message["content"]) for message in row if message["role"] == "user"]


def _noting() -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()

    @toolset.tool
    def note(ctx: RunContext[Any]) -> str:
        ctx.enqueue("and be quick")
        return "noted"

    return toolset


_NOTE = {0: DeltaToolCall(name="note", json_args="{}", tool_call_id="c1")}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("steered", [False, True])
async def test_resuming_an_image_run_after_a_fork_keeps_the_image_and_not_the_fork(
    steered: bool,
) -> None:
    store = _ThreadStore()
    steps = [*([_NOTE] if steered else []), *["same"] * 4]
    view = _scripted(await _user_named("forker"), store, steps, toolsets=[_noting()])
    await _say(view, "r1", "one")
    first = list(_row(store))
    await _say(view, "r2", [_image()], seen=first)
    await _say(view, "r4", "branch", "r1", seen=first)
    await _say(view, "r5", "five", "r2")

    assert _users(_row(store)) == [("u-r1", "one"), ("u-r2", [_image()]), ("u-r5", "five")]
    assert [text for text in _contents(_row(store), "assistant") if text] == ["same"] * 3


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("prompt", "branch", "answers", "thread"),
    [
        (_captioned("two"), "branch", ("a", "b", "c", "d"), "t1"),
        (_captioned("two"), [_image(_OTHER_PNG)], ("same",) * 4, "t1"),
        ([_image()], [_image(_OTHER_PNG)], ("same",) * 4, "t1"),
        ([_image()], "branch", ("a", "b", "c", "d"), "t1"),
        ([_image()], "branch", ("same",) * 4, "t2"),
        ([_LINKED, _image()], "branch", ("same",) * 4, "t1"),
    ],
    ids=[
        "captioned",
        "captioned-image-branch",
        "image-branch",
        "different",
        "new-thread",
        "linked",
    ],
)
async def test_a_resumed_image_prompt_is_stored_whole_after_a_fork(
    prompt: Any, branch: Any, answers: Any, thread: str
) -> None:
    store = _ThreadStore()
    view = _scripted(await _user_named("resumer"), store, answers)
    await _say(view, "r1", "one")
    await _say(view, "r2", prompt, "r1")
    await _say(view, "r4", branch, "r1")
    await _say(view, "r5", "five", "r2", thread_id=thread)

    row = _row(store, thread)
    assert _users(row) == [("u-r1", "one"), ("u-r2", prompt), ("u-r5", "five")]
    assert _contents(row, "assistant") == [answers[0], answers[1], answers[3]]


class _FoldsTheMiddle(AbstractCapability[Any]):
    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        if len(request_context.messages) > 3:
            note = ModelRequest(parts=[UserPromptPart("All of it so far, in short.")])
            request_context.messages = [request_context.messages[0], note]
            ctx.messages[:] = request_context.messages
        return request_context


async def _folded_thread(prompt: Any, answers: Any) -> list[dict[str, Any]]:
    """The row after four turns on a host that folds history, the second being ``prompt``."""
    store = _ThreadStore()
    view = _scripted(await _user_named("folding"), store, answers, capabilities=[_FoldsTheMiddle()])
    await _say(view, "r1", "one")
    await _say(view, "r2", prompt, "r1")
    await _say(view, "r3", "three", "r2")
    await _say(view, "r4", "four", "r3")
    return _row(store)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("prompt", ["two", _captioned("two"), [_image()]])
async def test_a_folded_history_with_different_replies_keeps_the_stored_thread(prompt: Any) -> None:
    """A guard: the stored row answers here, whatever the resumed history has lost."""
    row = await _folded_thread(prompt, ("a", "b", "c", "d"))

    assert [content for _, content in _users(row)] == ["one", prompt, "three", "four"]
    assert _contents(row, "assistant") == ["a", "b", "c", "d"]


@pytest.mark.django_db(transaction=True)
async def test_a_folded_history_with_identical_replies_can_lose_stored_turns() -> None:
    row = await _folded_thread("two", ("same",) * 4)

    assert [content for _, content in _users(row)] == ["one", "four"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("earlier", "left"),
    [(_captioned("both"), [[{"type": "text", "text": "both"}]]), ([_image()], [])],
    ids=["captioned", "image-only"],
)
async def test_of_prompts_sent_in_one_turn_only_the_last_keeps_its_image(
    earlier: Any, left: Any
) -> None:
    store = _ThreadStore()
    view = _scripted(await _user_named("batcher"), store, ("a", "b", "c", "d", "e"))
    await _say(view, "r1", "one")
    sent = {"id": "u-earlier", "role": "user", "content": earlier}
    await _say(view, "r2", [_image(_OTHER_PNG)], "r1", seen=[sent])
    await _say(view, "r4", "branch", "r1")
    await _say(view, "r5", "five", "r2")

    contents = [content for _, content in _users(_row(store))]
    assert contents == ["one", *left, [_image(_OTHER_PNG)], "five"]


@pytest.mark.django_db(transaction=True)
async def test_an_image_sent_after_a_run_that_failed_unanswered_is_lost_to_a_fork() -> None:
    async def stream(messages: Any, info: Any) -> Any:
        if len(messages) == 5 and len(messages[-1].parts) == 1:
            raise RuntimeError("the provider went away")
        if len(messages) == 3 and messages[-1].parts[-1].content == "two":
            yield _NOTE
        else:
            yield "same"

    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.tool_plain(lambda: "noted", name="note")
    store, user = _ThreadStore(), await _user_named("retrier")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        toolsets=[toolset],
    )
    await _say(view, "r1", "one")
    failed = _body([_user("u-r2", "two")], run_id="r2")
    assert "RUN_ERROR" in await _drain(await view(_post(failed), resume_from="r1"))
    await _say(view, "r3", _captioned("again"), "r2")
    await _say(view, "r4", "branch", "r1")
    await _say(view, "r5", "five", "r3")

    contents = [content for _, content in _users(_row(store))]
    assert contents == ["one", "two", [{"type": "text", "text": "again"}], "five"]


@pytest.mark.django_db(transaction=True)
async def test_a_text_sent_after_an_image_in_one_turn_is_stored_as_sent() -> None:
    store = _ThreadStore()
    view = _scripted(await _user_named("then-text"), store, ("a", "b", "c", "d"))
    await _say(view, "r1", "one")
    earlier = {"id": "u-earlier", "role": "user", "content": _captioned("look")}
    await _say(view, "r2", "and this", "r1", seen=[earlier])
    await _say(view, "r4", "branch", "r1")
    await _say(view, "r5", "five", "r2")

    texts = [content for _, content in _users(_row(store))]
    assert texts == ["one", [{"type": "text", "text": "look"}], "and this", "five"]


@pytest.mark.django_db(transaction=True)
async def test_resuming_again_and_again_stores_the_image_once() -> None:
    store = _ThreadStore()
    view = _scripted(await _user_named("again"), store, ["same"] * 9)
    await _say(view, "r1", "one")
    await _say(view, "r2", [_image()], "r1")
    for turn in range(3):
        await _say(view, f"branch-{turn}", "branch", "r1")
        await _say(view, f"next-{turn}", "next", f"next-{turn - 1}" if turn else "r2")

        assert json.dumps(_row(store)).count(_PNG) == 1


@pytest.mark.django_db(transaction=True)
async def test_another_user_cannot_resume_an_image_run_into_their_thread() -> None:
    store = _ThreadStore()
    await _say(_scripted(await _user_named("owner"), store, ["a"]), "r1", [_image()])
    other = _scripted(await _user_named("stranger"), store, ["b"])
    body = _body([_user("u-r2", "two")], run_id="r2", thread_id="t2")

    response = await other(_post(body), resume_from="r1")

    assert response.status_code == 404
    assert "t2" not in store.rows


# --- What the server loads is never stored -----------------------------------------


async def _uploaded(user: Any, data: bytes, mime: str) -> str:
    request = _post(b"{}")
    request.user = user
    upload = SimpleUploadedFile("shown", data, mime)
    return (await DefaultAttachmentStore().save(upload, request=request)).id


def _reading(attachment_id: str) -> DeltaToolCall:
    args = json.dumps({"attachment_id": attachment_id})
    return DeltaToolCall(name="read_attachment", json_args=args, tool_call_id="c-read")


@pytest.mark.django_db(transaction=True)
async def test_an_attachment_the_server_read_is_not_stored_by_a_resume() -> None:
    store, user = _ThreadStore(), await _user_named("attacher")
    reading = {0: _reading(await _uploaded(user, _PDF, "application/pdf"))}
    view = _scripted(
        user,
        store,
        ["a", reading, "b", "c", "d"],
        attachment_store=DefaultAttachmentStore(),
    )
    await _say(view, "r1", "one")
    await _say(view, "r2", _captioned("compare"), "r1")
    await _say(view, "r4", "branch", "r1")
    await _say(view, "r5", "five", "r2")

    assert _users(_row(store))[1] == ("u-r2", _captioned("compare"))
    assert len(_users(_row(store))) == 3
    assert b64encode(_PDF).decode() not in json.dumps(_row(store))


async def _parked(user: Any, thread_id: str) -> None:
    request = _post(b"{}")
    request.user = user
    for _ in range(300):
        state = await DefaultRunStore().get(thread_id, request=request)
        if state is not None and state.status is ThreadRunStatus.WAITING:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the run never parked")


@pytest.mark.django_db(transaction=True)
async def test_a_file_read_beside_an_answered_question_is_not_stored_under_the_answer() -> None:
    toolset: FunctionToolset[Any] = FunctionToolset()

    @toolset.tool_plain
    def ask() -> str:
        raise CallDeferred

    store, user = _ThreadStore(), await _user_named("asked")
    reading = _reading(await _uploaded(user, _PDF, "application/pdf"))
    asking = DeltaToolCall(name="ask", json_args="{}", tool_call_id="c-ask")
    view = _scripted(
        user,
        store,
        ["a", {0: reading, 1: asking}, "b", "c", "d"],
        attachment_store=DefaultAttachmentStore(),
        run_store=DefaultRunStore(),
        toolsets=[toolset],
    )
    await _say(view, "r1", "one")
    await _say(view, "r2", "two", "r1")
    await _parked(user, "t1")
    answer = {"id": "answer", "role": "tool", "toolCallId": "c-ask", "content": "red"}
    await _drain(await view(_post(_body([answer], run_id="r3")), resume_from="r2"))
    await _say(view, "r4", "branch", "r1")
    await _say(view, "r5", "five", "r3")

    assert _users(_row(store)) == [("u-r1", "one"), ("u-r2", "two"), ("u-r5", "five")]
    assert b64encode(_PDF).decode() not in json.dumps(_row(store))


class _ResolvesTheReference(AbstractCapability[Any]):
    """Puts a server's file into the prompt that shows an image, or beside it in its request."""

    def __init__(self, data: bytes, mime: str, *, beside: bool) -> None:
        self._file, self._beside = BinaryContent(data=data, media_type=mime), beside

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        request = request_context.messages[-1]
        shown = request.parts[-1]
        if not isinstance(shown.content, str):
            if self._beside:
                request.parts = [*request.parts, UserPromptPart([self._file])]
            else:
                shown.content = [*shown.content, self._file]
        return request_context


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("data", "mime", "beside", "stored"),
    [
        (_PDF, "application/pdf", False, _captioned("see")),
        (b"hi\n", "image/png", False, _captioned("see")),
        (_PDF, "application/pdf", True, [{"type": "text", "text": "see"}]),
    ],
    ids=["another-file", "the-same-bytes", "a-prompt-of-its-own"],
)
async def test_a_file_the_host_adds_to_the_clients_prompt_is_not_stored_by_a_resume(
    data: bytes, mime: str, beside: bool, stored: Any
) -> None:
    store = _ThreadStore()
    resolves = _ResolvesTheReference(data, mime, beside=beside)
    view = _scripted(await _user_named("host"), store, "abcd", capabilities=[resolves])
    await _say(view, "r1", "one")
    await _say(view, "r2", _captioned("see"), "r1")
    await _say(view, "r4", "branch", "r1")
    await _say(view, "r5", "five", "r2")

    assert [content for _, content in _users(_row(store))] == ["one", stored, "five"]


_SERVER_FILE = b"bytes the server enqueued, never the client's"


def _enqueuing_a_file() -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()
    file = BinaryContent(data=_SERVER_FILE, media_type="image/png")

    @toolset.tool
    def note(ctx: RunContext[Any]) -> str:
        ctx.enqueue("look", file, priority="when_idle")
        return "noted"

    return toolset


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("cut", ["fork", "row-lost"])
async def test_a_file_a_tool_enqueued_is_not_stored_when_the_client_posts_its_thread(
    cut: str,
) -> None:
    store = _ThreadStore()
    steps = ["z", _NOTE, "a", "a-idle", "b", "c", "d"]
    view = _scripted(await _user_named("enqueuer"), store, steps, toolsets=[_enqueuing_a_file()])
    await _say(view, "r0", "zero")
    await _say(view, "r1", "one", "r0")
    await _say(view, "r2", _captioned("two"), seen=_row(store))
    if cut == "fork":
        await _say(view, "r4", "branch", "r0")
    else:
        store.rows.clear()
    await _say(view, "r5", "five", "r2")

    assert b64encode(_SERVER_FILE).decode() not in json.dumps(_row(store))
    assert ("u-r2", _captioned("two")) in _users(_row(store))


@pytest.mark.django_db(transaction=True)
async def test_a_failed_image_prompt_joins_the_next_prompt_and_loses_its_image() -> None:
    async def stream(messages: Any, info: Any) -> Any:
        if not isinstance(messages[-1].parts[-1].content, str):
            raise RuntimeError("the provider went away")
        yield "same"

    store, user = _ThreadStore(), await _user_named("failer")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
    )
    await _say(view, "r1", "one")
    held = [*_row(store), _user("u-r2", _captioned("two"))]
    failed = _body([held[-1]], run_id="r2")
    assert "RUN_ERROR" in await _drain(await view(_post(failed), resume_from="r1"))
    await _say(view, "r3", "three", seen=held)
    await _say(view, "r4", "branch", "r1")
    await _say(view, "r5", "five", "r3")

    row = _row(store)
    assert [content for _, content in _users(row)] == [
        "one",
        [{"type": "text", "text": "two"}],
        "three",
        "five",
    ]
    assert "u-r2" not in [message["id"] for message in row]
    assert _PNG not in json.dumps(row)


def _returning(value: Any) -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.tool_plain(lambda: value, name="note")
    return toolset


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("nested", [False, True], ids=["bare", "nested"])
async def test_a_file_a_tool_returns_stays_in_its_tool_result_after_a_resume(nested: bool) -> None:
    file = BinaryContent(data=_SERVER_FILE, media_type="image/png")
    store = _ThreadStore()
    toolsets = [_returning({"file": file} if nested else file)]
    view = _scripted(
        await _user_named("returner"), store, [_NOTE, "a", "b", "c", "d"], toolsets=toolsets
    )
    await _say(view, "r1", "one")
    await _say(view, "r2", "two", "r1")
    await _say(view, "r3", "branch", "r1")
    await _say(view, "r4", "four", "r2")

    results = [message["content"] for message in _row(store) if message["role"] == "tool"]
    assert [b64encode(_SERVER_FILE).decode() in content for content in results] == [True]


def _enqueuing_only_a_file() -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()

    @toolset.tool
    def note(ctx: RunContext[Any]) -> str:
        ctx.enqueue(BinaryContent(data=_SERVER_FILE, media_type="image/png"), priority="when_idle")
        return "noted"

    return toolset


@pytest.mark.django_db(transaction=True)
async def test_a_file_a_tool_enqueued_is_not_stored_in_the_activity_it_streamed_as() -> None:
    store = _ThreadStore()
    steps = [_NOTE, "a", "a-idle"]
    view = _scripted(await _user_named("queuer"), store, steps, toolsets=[_enqueuing_a_file()])
    await _say(view, "r1", "one")

    (activity,) = [message for message in _row(store) if message["role"] == "activity"]
    assert b64encode(_SERVER_FILE).decode() not in json.dumps(_row(store))
    assert [m["content"] for m in activity["content"]["messages"]] == [
        [{"type": "text", "text": "look"}]
    ]


@pytest.mark.django_db(transaction=True)
async def test_an_activity_of_only_a_file_is_not_stored() -> None:
    store = _ThreadStore()
    steps = [_NOTE, "a", "a-idle", "b"]
    toolsets = [_enqueuing_only_a_file()]
    view = _scripted(await _user_named("fileonly"), store, steps, toolsets=toolsets)
    await _say(view, "r1", "one")
    await _say(view, "r2", "two", "r1")

    assert b64encode(_SERVER_FILE).decode() not in json.dumps(_row(store))
    assert [m["role"] for m in _row(store) if m["role"] == "activity"] == []
