from __future__ import annotations

from base64 import b64decode
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import ModelRequestNode, RunContext, ToolReturn
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.messages import BinaryContent, ModelRequest, TextContent, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.compaction import SlidingWindowCompaction

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import _body, _row, _user_named
from tests.agent.test_tool_messages_are_stored import said

_PNG, _OTHER_PNG = "aGkK", "Ym9v"
_NOTE = {0: DeltaToolCall(name="note", json_args="{}", tool_call_id="c1")}
_SEND = {0: DeltaToolCall(name="send", json_args="{}", tool_call_id="c2")}
_TELL = {0: DeltaToolCall(name="tell", json_args="{}", tool_call_id="c3")}
_DOWN = object()


def _image(value: str = _PNG) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "data", "value": value, "mimeType": "image/png"}}


def _captioned(text: str, value: str = _PNG) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text}, _image(value)]


def _prompt(name: str, content: Any) -> dict[str, Any]:
    metadata = {"attachments": [f"file-{name}"]}
    return {"id": name, "role": "user", "content": content, "metadata": metadata}


def _view(user: Any, store: _ThreadStore, *steps: Any, **options: Any) -> DjangoAGUIView:
    """A view whose model answers with ``steps`` in turn: a text, a tool call or a failure."""
    left = list(steps)

    async def stream(messages: Any, info: Any) -> Any:
        if (step := left.pop(0)) is _DOWN:
            raise RuntimeError("the provider went away")
        yield step

    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.tool_plain(lambda: "noted", name="note")
    told = said("m1", "told", role="user")
    toolset.tool_plain(lambda: ToolReturn("told", metadata=told), name="tell")

    @toolset.tool
    def send(ctx: RunContext[Any]) -> str:
        ctx.enqueue("again", BinaryContent(data=b64decode(_PNG), media_type="image/png"))
        return "sent"

    return DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        toolsets=[toolset],
        **options,
    )


async def _run(view: Any, run: str, *messages: Any, source: str | None = None, **into: Any) -> str:
    options = {} if source is None else {"resume_from": source}
    return await _drain(await view(_post(_body(list(messages), run_id=run, **into)), **options))


def _users(store: _ThreadStore, thread: str = "t1") -> list[dict[str, Any]]:
    return [
        {key: message[key] for key in ("id", "role", "content", "metadata") if key in message}
        for message in _row(store, thread)
        if message["role"] == "user"
    ]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first", [_captioned("both"), [_image()]], ids=["captioned", "image-only"])
async def test_each_of_two_prompts_sent_in_one_turn_comes_back_whole(first: Any) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("batcher"), store, *"abcd")
    one, five = _prompt("u1", "one"), _prompt("u5", "five")
    sent = [_prompt("u2", first), _prompt("u3", _captioned("and this", _OTHER_PNG))]
    await _run(view, "r1", one)
    await _run(view, "r2", *sent, source="r1")
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", five, source="r2")

    assert _users(store) == [one, *sent, five]


class _AddsAPrompt(AbstractCapability[Any]):
    """Puts a prompt of the host's own beside the one that shows an image."""

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        request = request_context.messages[-1]
        if not isinstance(request.parts[-1].content, str):
            request.parts = [*request.parts, UserPromptPart("Today is a Monday.")]
        return request_context


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_that_a_capability_added_one_to_comes_back_whole() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("host"), store, *"abcd", capabilities=[_AddsAPrompt()])
    one, two, five = _prompt("u1", "one"), _prompt("u2", _captioned("two")), _prompt("u5", "five")
    await _run(view, "r1", one)
    await _run(view, "r2", two, source="r1")
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", five, source="r2")

    assert _users(store) == [one, two, five]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("step", ["b", _DOWN], ids=["answered", "unanswered"])
async def test_a_killed_runs_prompt_comes_back_whole_where_a_host_adds_one(step: Any) -> None:
    store = _KilledStore()
    view = _view(
        await _user_named("host"),
        store,
        "a",
        step,
        "c",
        capabilities=[_AddsAPrompt()],
        run_store=DefaultRunStore(),
    )
    one, two = _prompt("u1", _captioned("one")), _prompt("u2", _captioned("two", _OTHER_PNG))
    await _run(view, "r1", one)
    store.killed = True
    await _run(view, "r2", two, source="r1")
    store.killed = False
    await _run(view, "r3", three := _prompt("u3", "three"), source="r2")

    assert _users(store) == [one, two, three]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_that_failed_unanswered_comes_back_whole_from_a_posted_thread() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("failer"), store, "a", _DOWN, *"bcd")
    one, two, three = _prompt("u1", "one"), _prompt("u2", _captioned("two")), _prompt("u3", "three")
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    await _run(view, "r3", *_row(store), three)
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", five := _prompt("u5", "five"), source="r3")

    assert _users(store) == [one, two, three, five]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_after_a_run_that_failed_past_a_tool_call_comes_back_whole() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("retrier"), store, "a", _NOTE, _DOWN, *"bcd")
    one, two, again = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u3", _captioned("again"))
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    await _run(view, "r3", again, source="r2")
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", five := _prompt("u5", "five"), source="r3")

    assert _users(store) == [one, two, again, five]


@pytest.mark.django_db(transaction=True)
async def test_a_failed_prompt_posted_again_beside_a_new_one_is_stored_once_as_last_sent() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("sender"), store, "a", _DOWN, *"bcd")
    one, two = _prompt("u1", "one"), _prompt("u2", _captioned("two"))
    edited, three = _prompt("u2", _captioned("two, edited", _OTHER_PNG)), _prompt("u3", "three")
    await _run(view, "r1", one)
    await _run(view, "r2", two, source="r1")
    await _run(view, "r3", edited, three, source="r2")
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", five := _prompt("u5", "five"), source="r3")

    assert _users(store) == [one, edited, three, five]


@pytest.mark.django_db(transaction=True)
async def test_two_prompts_in_a_row_that_both_failed_unanswered_come_back_whole() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("unlucky"), store, "a", _DOWN, _DOWN, *"bc")
    one, two = _prompt("u1", "one"), _prompt("u2", _captioned("two"))
    three = _prompt("u3", _captioned("three", _OTHER_PNG))
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    assert "RUN_ERROR" in await _run(view, "r3", three, source="r2")
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", five := _prompt("u5", "five"), source="r3")

    assert _users(store) == [one, two, three, five]


class _AddsAPromptEarly(AbstractCapability[Any]):
    """Puts a prompt of the host's own in the request before a snapshot of the run is taken."""

    async def before_node_run(self, ctx: Any, *, node: Any) -> Any:
        if isinstance(node, ModelRequestNode):
            node.request.parts = [*node.request.parts, UserPromptPart("Today is a Monday.")]
        return node


@pytest.mark.django_db(transaction=True)
async def test_a_failed_prompt_a_capability_added_one_to_comes_back_whole_from_the_next() -> None:
    store = _ThreadStore()
    host = [_AddsAPromptEarly()]
    view = _view(await _user_named("early"), store, "a", _DOWN, *"bcd", capabilities=host)
    one, two, three = _prompt("u1", "one"), _prompt("u2", _captioned("two")), _prompt("u3", "three")
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    await _run(view, "r3", three, source="r2")
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", five := _prompt("u5", "five"), source="r3")

    assert _users(store) == [one, two, three, five]


@pytest.mark.django_db(transaction=True)
async def test_a_run_goes_on_where_a_window_leaves_an_added_prompt_right_before_the_next() -> None:
    store = _ThreadStore()
    window = [SlidingWindowCompaction(keep_messages=1), CompactionThreshold(tokens=1)]
    host = [_AddsAPromptEarly(), *window]
    view = _view(await _user_named("windowed"), store, *"abc", capabilities=host)
    sent = [_prompt(name, _captioned(name)) for name in ("u1", "u2", "u3")]
    await _run(view, "r1", sent[0])
    await _run(view, "r2", sent[1], source="r1")
    body = await _run(view, "r3", sent[2], source="r2")

    assert "RUN_ERROR" not in body
    assert _users(store) == sent


async def _posted_again(first: list[Any], *again: Any) -> tuple[Any, Any]:
    """The prompts a run sent ``again`` after ``first`` ones stored, and what a resume stores."""
    store = _ThreadStore()
    view = _view(await _user_named("repeater"), store, *"abcdef")
    await _run(view, "r1", _prompt("u1", "one"))
    await _run(view, "r2", *first, source="r1")
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", *again, source="r2")
    saved = _users(store)
    await _run(view, "r5", _prompt("u4", "branch"), source="r1")
    await _run(view, "r6", _prompt("u5", "five"), source="r4")
    return saved, _users(store)[:-1]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_posted_again_beside_a_new_one_is_stored_where_it_was_first_sent() -> None:
    two, three = _prompt("u2", _captioned("two")), _prompt("u3", "three")
    saved, kept = await _posted_again([two], two, three)

    assert kept == saved == [_prompt("u1", "one"), two, three]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("also", [[], [_prompt("u6", "six")]], ids=["alone", "beside-another"])
async def test_an_edit_sent_beside_a_new_prompt_does_not_give_one_id_to_two_prompts(
    also: list[Any],
) -> None:
    edited, three = _prompt("u2", "two, edited"), _prompt("u3", "three")
    _, kept = await _posted_again([_prompt("u2", "two"), *also], edited, three)

    texts = ["one", "two", *("six" for _ in also), "two, edited", "three"]
    assert [message["content"] for message in kept] == texts
    assert len({message["id"] for message in kept}) == len(texts)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("unanswered", [_captioned("three"), [_image()]], ids=["text", "image"])
async def test_a_failed_prompt_that_a_later_edit_cut_does_not_come_back(unanswered: Any) -> None:
    store = _KilledStore()
    steps, runs = ["a", "b", _DOWN, "c", "d"], DefaultRunStore()
    view = _view(await _user_named("editor"), store, *steps, run_store=runs)
    one, four = _prompt("u1", "one"), _prompt("u4", _captioned("four"))
    edited = _prompt("u2", _captioned("two, edited"))
    await _run(view, "r1", one)
    store.killed = True
    await _run(view, "r2", _prompt("u2", "two"), source="r1")
    assert "RUN_ERROR" in await _run(view, "r3", _prompt("u3", unanswered), source="r2")
    await _run(view, "r4", edited, four, source="r3")
    store.killed = False
    await _run(view, "r5", five := _prompt("u5", "five"), source="r4")

    assert _users(store) == [one, edited, four, five]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("before", [[], [_prompt("u0", "zero")]], ids=["first-turn", "later-turn"])
async def test_a_prompt_sent_beside_a_killed_edit_and_again_keeps_those_before_the_edit(
    before: list[Any],
) -> None:
    store = _KilledStore()
    view = _view(await _user_named("again"), store, *"abcd")
    one, three = _prompt("u1", _captioned("one")), _prompt("u3", "three")
    if before:
        await _run(view, "r0", *before)
    await _run(view, "r1", one, _prompt("u2", "two"), source="r0" if before else None)
    store.killed = True
    await _run(view, "r2", three, _prompt("u2", "two, edited"), source="r1")
    store.killed = False
    await _run(view, "r3", three, source="r2")

    assert _users(store) == [*before, one, three]


class _AddsARequest(AbstractCapability[Any]):
    """Adds a prompt of the server's own, in a request of its own."""

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        request_context.messages.append(ModelRequest([UserPromptPart("Today is a Monday.")]))
        return request_context


@pytest.mark.django_db(transaction=True)
async def test_a_request_a_host_added_is_not_taken_for_the_one_a_later_branch_holds() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("dated"), store, *"abcd", capabilities=[_AddsARequest()])
    two = _prompt("u2", _captioned("two"))
    await _run(view, "r1", _prompt("u1", "one"))
    await _run(view, "r2", two, source="r1")
    saved = [message["content"] for message in _users(store)]
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", _prompt("u5", "five"), source="r2")

    kept = _users(store)
    assert two in kept
    assert [message["content"] for message in kept] == [*saved, "five", "Today is a Monday."]


@pytest.mark.django_db(transaction=True)
async def test_a_message_a_tool_enqueued_is_not_taken_for_the_prompt_that_reads_the_same() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("steered"), store, "a", _SEND, _DOWN, *"bcd")
    one, two, again = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u3", _captioned("again"))
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    await _run(view, "r3", again, source="r2")
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", five := _prompt("u5", "five"), source="r3")

    assert _users(store) == [one, two, again, five]
    (sent,) = [message for message in _row(store) if message["role"] == "activity"]
    assert "again" in str(sent["content"]) and _PNG not in str(sent["content"])


@pytest.mark.django_db(transaction=True)
async def test_a_message_with_nothing_in_it_does_not_shift_what_the_next_ones_carry() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("blank"), store, *"abcd")
    one, two, three = _prompt("u1", "one"), _prompt("u2", _captioned("two")), _prompt("u3", "three")
    await _run(view, "r1", one)
    await _run(view, "r2", _prompt("u0", []), two, three, source="r1")
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", five := _prompt("u5", "five"), source="r2")

    assert _users(store) == [one, two, three, five]


class _Rewrites(AbstractCapability[Any]):
    """Changes the prompts of the last request before the model reads them."""

    def __init__(self, rewrite: Any) -> None:
        self._rewrite = rewrite

    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        request = request_context.messages[-1]
        if len(request.parts) > 1:
            request.parts = self._rewrite(request.parts)
        return request_context


def _shouted(part: UserPromptPart) -> UserPromptPart:
    text, image = part.content
    return UserPromptPart([str(text).upper(), image])


async def _rewritten(rewrite: Any, *sent: Any) -> list[dict[str, Any]]:
    """The prompts a resume brings back of a run that was ``sent`` them on such a host."""
    store = _ThreadStore()
    view = _view(await _user_named("host"), store, *"abcd", capabilities=[_Rewrites(rewrite)])
    await _run(view, "r1", _prompt("u1", "one"))
    await _run(view, "r2", *sent, source="r1")
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", _prompt("u5", "five"), source="r2")
    return _users(store)[1:-1]


_LOOK, _LOOK_TOO = _prompt("u2", _captioned("look")), _prompt("u3", _captioned("look", _OTHER_PNG))


@pytest.mark.django_db(transaction=True)
async def test_of_two_prompts_with_one_text_the_files_tell_which_one_a_host_left_out() -> None:
    kept = await _rewritten(lambda parts: parts[1:], _LOOK, _LOOK_TOO)

    assert kept == [_LOOK_TOO]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_whose_text_a_host_annotated_is_told_from_the_one_it_left_out() -> None:
    def annotates_the_first(parts: Any) -> Any:
        text, image = parts[0].content
        return [UserPromptPart([TextContent(text, metadata={"seen": True}), image])]

    (kept,) = await _rewritten(annotates_the_first, _LOOK, _prompt("u3", "three"))

    assert (kept["id"], kept["content"]) == ("u2", _LOOK["content"])


@pytest.mark.django_db(transaction=True)
async def test_prompts_a_host_rewrote_keep_their_own_files_and_ids() -> None:
    kept = await _rewritten(lambda parts: [_shouted(part) for part in parts], _LOOK, _LOOK_TOO)

    shouted = _captioned("LOOK"), _captioned("LOOK", _OTHER_PNG)
    assert kept == [_prompt("u2", shouted[0]), _prompt("u3", shouted[1])]


@pytest.mark.django_db(transaction=True)
async def test_a_file_a_host_added_leaves_each_prompt_what_it_was_sent_with() -> None:
    def adds_a_file(parts: Any) -> Any:
        file = BinaryContent(data=b"the server's", media_type="image/png")
        # The other prompt is rewritten, so only the text tells which one the file went into.
        return [UserPromptPart([*parts[0].content, file]), UserPromptPart("rewritten")]

    kept = await _rewritten(adds_a_file, _LOOK, _prompt("u3", "three"))

    assert kept == [_LOOK, _prompt("u3", "rewritten")]


@pytest.mark.django_db(transaction=True)
async def test_a_file_a_host_added_beside_a_prompt_of_its_own_changes_no_posted_one() -> None:
    def adds_both(parts: Any) -> Any:
        file = BinaryContent(data=b"the server's", media_type="image/png")
        return [parts[0], UserPromptPart([*parts[1].content, file]), UserPromptPart("A Monday.")]

    kept = await _rewritten(adds_both, _LOOK, _prompt("u3", _captioned("three")))

    assert kept == [_LOOK, _prompt("u3", _captioned("three"))]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_nothing_tells_from_what_a_host_added_is_not_dropped() -> None:
    def rewrites_and_adds(parts: Any) -> Any:
        return [parts[0], _shouted(parts[1]), UserPromptPart("Today is a Monday.")]

    kept = await _rewritten(rewrites_and_adds, _LOOK, _prompt("u3", _captioned("three")))

    assert [message["content"] for message in kept] == [
        _LOOK["content"],
        [{"type": "text", "text": "THREE"}],
        "Today is a Monday.",
    ]


@pytest.mark.django_db(transaction=True)
async def test_an_edit_takes_out_the_turns_of_killed_runs_that_posted_the_whole_thread() -> None:
    store, runs = _KilledStore(), DefaultRunStore()
    view = _view(await _user_named("whole"), store, *"abcd", run_store=runs)
    await _run(view, "r1", _prompt("u1", _captioned("one")))
    store.killed = True
    await _run(view, "r2", *_row(store), _prompt("u2", "two"))
    await _run(view, "r3", _prompt("u2", "two, edited"), source="r2")
    store.killed = False
    await _run(view, "r4", edited := _prompt("u1", _captioned("one, edited")), source="r3")

    assert _users(store) == [edited]
    assert [message["role"] for message in _row(store)] == ["user", "assistant"]


@pytest.mark.django_db(transaction=True)
async def test_an_edit_that_was_saved_stays_after_a_killed_run_where_a_host_adds_a_prompt() -> None:
    store, runs = _KilledStore(), DefaultRunStore()
    host = [_AddsAPrompt()]
    view = _view(await _user_named("host"), store, *"abcd", capabilities=host, run_store=runs)
    edited, two, three = _prompt("u1", [_image()]), _prompt("u2", "two"), _prompt("u3", "three")
    await _run(view, "r1", _prompt("u1", "first"))
    await _run(view, "r2", edited, source="r1")
    store.killed = True
    await _run(view, "r3", two, source="r2")
    store.killed = False
    await _run(view, "r4", three, source="r3")

    assert _users(store) == [edited, two, three]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("killed", "beside"),
    [(False, []), (True, []), (True, [_prompt("u3", "three")])],
    ids=["saved", "killed", "killed-with-two"],
)
async def test_a_prompt_sent_again_with_another_image_beside_a_new_one_shows_that_image(
    killed: bool, beside: list[Any]
) -> None:
    store = _KilledStore()
    view = _view(await _user_named("swapper"), store, *"abc")
    one, swapped = _prompt("u1", "one"), _prompt("u2", _captioned("two", _OTHER_PNG))
    await _run(view, "r1", one)
    store.killed = killed
    await _run(view, "r2", _prompt("u2", _captioned("two")), *beside, source="r1")
    store.killed = False
    await _run(view, "r3", swapped, four := _prompt("u4", "four"), source="r2")

    assert _users(store) == [one, swapped, *beside, four]


_LOGGED = pytest.mark.parametrize("logged", [False, True], ids=["steps", "runs"])


@pytest.mark.django_db(transaction=True)
async def test_a_branch_from_the_first_of_two_killed_runs_keeps_what_a_tool_sent() -> None:
    store = _KilledStore()
    view = _view(await _user_named("sender"), store, _TELL, *"abcde")
    sent = _prompt("u1", "one"), _prompt("u2", "two")
    await _run(view, "r0", _prompt("u0", "zero"))
    turn = _row(store)
    store.killed = True
    await _run(view, "r1", *sent, source="r0")
    await _run(view, "r2", _prompt("u1", "one, edited"), source="r1")
    store.killed = False
    await _run(view, "r3", _prompt("u1", "one, edited again"), source="r2")
    await _run(view, "r4", five := _prompt("u5", "five"), source="r1")

    assert [message["content"] for message in turn if message["role"] == "user"][1] == "told"
    assert _row(store)[: len(turn)] == turn
    assert _users(store)[-3:] == [*sent, five]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("middle", "logged"),
    [("two", False), ([_image()], False), ([_image()], True)],
    ids=["text", "image", "image-with-runs"],
)
async def test_a_branch_from_the_first_of_two_killed_runs_holds_each_answer_once(
    middle: Any, logged: bool
) -> None:
    store = _KilledStore()
    options = {"run_store": DefaultRunStore()} if logged else {}
    steps = "hello", "first", "second", "third", "fourth"
    view = _view(await _user_named("rewinder"), store, *steps, **options)
    edit = [_image(_OTHER_PNG)] if isinstance(middle, list) else "two, edited"
    zero, five = _prompt("u0", "zero"), _prompt("u5", "five")
    sent = _prompt("u1", "one"), _prompt("u2", middle), _prompt("u3", "three")
    await _run(view, "r0", zero)
    store.killed = True
    await _run(view, "r1", *sent, source="r0")
    await _run(view, "r2", _prompt("u2", edit), source="r1")
    store.killed = False
    await _run(view, "r3", _prompt("u2", "two, edited again"), source="r2")
    await _run(view, "r4", five, source="r1")

    assert _users(store) == [zero, *sent, five]
    answers = [message["content"] for message in _row(store) if message["role"] == "assistant"]
    assert answers == ["hello", "first", "fourth"]


@pytest.mark.django_db(transaction=True)
async def test_a_branch_from_a_killed_first_run_cuts_the_thread_from_its_first_prompt() -> None:
    store = _KilledStore()
    view = _view(await _user_named("opener"), store, "first", "second", "third", "fourth")
    sent = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u3", "three")
    store.killed = True
    await _run(view, "r1", *sent)
    await _run(view, "r2", _prompt("u1", "one, edited"), source="r1")
    store.killed = False
    await _run(view, "r3", _prompt("u1", "one, edited again"), source="r2")
    await _run(view, "r4", five := _prompt("u5", "five"), source="r1")

    assert _users(store) == [*sent, five]
    answers = [message["content"] for message in _row(store) if message["role"] == "assistant"]
    assert answers == ["first", "fourth"]


@pytest.mark.django_db(transaction=True)
@_LOGGED
async def test_a_resume_keeps_the_order_the_run_it_resumes_stored(logged: bool) -> None:
    store = _ThreadStore()
    options = {"run_store": DefaultRunStore()} if logged else {}
    view = _view(await _user_named("orderer"), store, *"abcd", **options)
    one = _prompt("u1", "one")
    await _run(view, "r1", one)
    await _run(view, "r2", _prompt("u2", "two"), source="r1")
    await _run(view, "r3", _prompt("u2", "two, edited"), one, source="r2")
    stored = _row(store)
    await _run(view, "r4", _prompt("u3", "three"), source="r3")

    assert _row(store)[: len(stored)] == stored


@pytest.mark.django_db(transaction=True)
async def test_a_branch_after_a_compaction_drops_the_edit_of_the_other_branch() -> None:
    store = _KilledStore()
    window = [SlidingWindowCompaction(keep_messages=1), CompactionThreshold(tokens=1)]
    view = _view(await _user_named("compacted"), store, *"abcde", capabilities=window)
    zero, five = _prompt("u0", "zero"), _prompt("u5", "five")
    sent = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u3", "three")
    await _run(view, "r0", zero)
    store.killed = True
    await _run(view, "r1", *sent, source="r0")
    await _run(view, "r2", _prompt("u2", "two, edited"), source="r1")
    store.killed = False
    await _run(view, "r3", _prompt("u2", "two, edited again"), source="r2")
    await _run(view, "r4", five, source="r1")

    assert _users(store) == [zero, *sent, five]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_the_resumed_run_was_sent_twice_is_not_taken_for_a_moved_one() -> None:
    store = _KilledStore()
    runs = DefaultRunStore()
    view = _view(await _user_named("repeater"), store, *"abcde", run_store=runs)
    await _run(view, "r1", _prompt("u1", "one"))
    store.killed = True
    await _run(view, "r2", _prompt("u2", "two"), _prompt("u1", "one, edited"), source="r1")
    await _run(view, "r3", two := _prompt("u2", "two, edited"), source="r2")
    store.killed = False
    sent = _prompt("u1", "one, edited again"), _prompt("u3", "three")
    await _run(view, "r4", *sent, source="r3")
    await _run(view, "r5", four := _prompt("u4", "four"), source="r4")

    assert _users(store) == [two, *sent, four]


@pytest.mark.django_db(transaction=True)
async def test_a_run_cut_from_the_history_still_counts_as_one_that_was_sent_the_prompt() -> None:
    store = _KilledStore()
    runs = DefaultRunStore()
    view = _view(await _user_named("counter"), store, *"abcdef", run_store=runs)
    one, eight = _prompt("u1", "one"), _prompt("u8", "eight")
    two, eleven = _prompt("u2", "two, edited"), _prompt("u11", "eleven")
    await _run(view, "r1", one)
    store.killed = True
    await _run(view, "r2", _prompt("u2", "two"), _prompt("u1", [_image()]), source="r1")
    await _run(view, "r3", two, eight, _prompt("u9", "nine"), source="r2")
    store.killed = False
    await _run(view, "r4", eight, source="r3")
    store.killed = True
    await _run(view, "r5", eleven, source="r4")
    store.killed = False
    await _run(view, "r6", eleven, source="r5")

    assert _users(store) == [one, two, eight, eleven]


@pytest.mark.django_db(transaction=True)
@_LOGGED
@pytest.mark.parametrize("hosts", [[], [_AddsAPrompt]], ids=["plain", "host"])
async def test_a_killed_prompt_is_not_taken_for_one_of_another_branch_that_reads_the_same(
    hosts: Any, logged: bool
) -> None:
    store = _KilledStore()
    options = {"run_store": DefaultRunStore()} if logged else {}
    caps = [host() for host in hosts]
    view = _view(await _user_named("twin"), store, *"abcd", capabilities=caps, **options)
    one, five = _prompt("u1", "one"), _prompt("u5", "five")
    twin, own = _prompt("u2", _captioned("same")), _prompt("u3", _captioned("same"))
    await _run(view, "r1", one)
    await _run(view, "r2", twin, source="r1")
    store.killed = True
    await _run(view, "r3", own, source="r1")
    store.killed = False
    await _run(view, "r4", five, source="r3")

    assert _users(store) == [one, own, five]


@pytest.mark.django_db(transaction=True)
@_LOGGED
async def test_a_thread_whose_every_run_was_killed_keeps_the_id_of_each_prompt(
    logged: bool,
) -> None:
    store = _KilledStore()
    options = {"run_store": DefaultRunStore()} if logged else {}
    view = _view(await _user_named("unlucky"), store, *"abc", **options)
    first = _prompt("u1", _captioned("one")), _prompt("u2", "two")
    second = _prompt("u3", _captioned("three")), _prompt("u4", "four")
    store.killed = True
    await _run(view, "r1", *first)
    await _run(view, "r2", *second, source="r1")
    store.killed = False
    await _run(view, "r3", five := _prompt("u5", "five"), source="r2")

    assert _users(store) == [*first, *second, five]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_its_run_never_saw_is_not_stored_for_one_that_reads_the_same() -> None:
    store = _ThreadStore()
    options = {"run_store": DefaultRunStore(), "capabilities": [_AddsAPrompt()]}
    view = _view(await _user_named("twin"), store, *"abc", **options)
    one, five = _prompt("u1", _captioned("same")), _prompt("u5", "five")
    ahead = _prompt("u2", "two"), _prompt("u3", _captioned("same"))
    await _run(view, "r1", one)
    await _run(view, "r2", *ahead, one, source="r1")
    await _run(view, "r3", five, source="r1")

    assert _users(store) == [one, five]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("logged", [False, True], ids=["steps", "runs"])
@pytest.mark.parametrize("failures", [0, 1], ids=["one-failure", "two-failures"])
async def test_two_prompts_sent_to_killed_runs_after_a_failed_tool_call_come_back_whole(
    logged: bool, failures: int
) -> None:
    store = _KilledStore()
    options = {"run_store": DefaultRunStore()} if logged else {}
    steps = ["a", _NOTE, *[_DOWN] * (1 + failures), *"bcd"]
    view = _view(await _user_named("twice"), store, *steps, **options)
    one, two, five = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u5", "five")
    failed = [_prompt("u0", _captioned("failed"))][:failures]
    three, four = _prompt("u3", _captioned("three", _OTHER_PNG)), _prompt("u4", "four")
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    for prompt in failed:
        assert "RUN_ERROR" in await _run(view, "r0", prompt, source="r2")
    store.killed = True
    await _run(view, "r3", three, source="r0" if failed else "r2")
    await _run(view, "r4", four, source="r3")
    store.killed = False
    await _run(view, "r5", five, source="r4")

    assert _users(store) == [one, two, *failed, three, four, five]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_two_killed_runs_left_standing_is_cut_where_it_is_sent_again() -> None:
    store = _KilledStore()
    view = _view(await _user_named("cutter"), store, "a", _DOWN, *"bc", run_store=DefaultRunStore())
    beside = _prompt("u2", "two"), _prompt("u3", "three"), _prompt("u4", "four")
    await _run(view, "r1", _prompt("u1", "one"))
    store.killed = True
    await _run(view, "r2", _prompt("u1", "one, edited"), *beside, source="r1")
    await _run(view, "r3", _prompt("u3", "three, edited"), source="r2")
    store.killed = False
    five, again = _prompt("u5", "five"), _prompt("u1", "one, edited again")
    await _run(view, "r4", five, again, source="r3")

    assert _users(store) == [five, again]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("logged", [False, True], ids=["steps", "runs"])
@pytest.mark.parametrize("step", ["b", _DOWN], ids=["answered", "failed"])
async def test_prompts_sent_together_to_one_killed_run_after_a_failed_tool_call_come_back_whole(
    step: Any, logged: bool
) -> None:
    store = _KilledStore()
    options = {"run_store": DefaultRunStore()} if logged else {}
    view = _view(await _user_named("once"), store, "a", _NOTE, _DOWN, step, "c", **options)
    one, two, six = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u6", "six")
    ahead = _prompt("u3", [_image(_OTHER_PNG)]), _prompt("u4", _captioned("four"))
    last = _prompt("u5", _captioned("five", _OTHER_PNG))
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    store.killed = True
    await _run(view, "r3", *ahead, last, source="r2")
    store.killed = False
    await _run(view, "r4", six, source="r3")

    assert _users(store) == [one, two, *ahead, last, six]


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_of_a_killed_run_sent_again_as_it_was_drops_the_one_after_it() -> None:
    store = _KilledStore()
    view = _view(await _user_named("repeater"), store, *"abcd")
    one, two, four = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u4", "four")
    await _run(view, "r1", one)
    store.killed = True
    await _run(view, "r2", two, _prompt("u3", "three"), source="r1")
    store.killed = False
    await _run(view, "r3", two, source="r2")
    await _run(view, "r4", four, source="r3")

    assert _users(store) == [one, two, four]


@pytest.mark.django_db(transaction=True)
async def test_an_edit_to_only_an_image_is_not_in_the_log_of_a_killed_run() -> None:
    store = _KilledStore()
    view = _view(await _user_named("logged"), store, *"abcd", run_store=DefaultRunStore())
    one, two, three = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u3", "three")
    four, five = _prompt("u4", "four"), _prompt("u5", "five")
    await _run(view, "r1", one)
    store.killed = True
    await _run(view, "r2", two, three, source="r1")
    await _run(view, "r3", four, _prompt("u2", [_image()]), source="r2")
    store.killed = False
    await _run(view, "r4", five, source="r3")

    texts = [(prompt["id"], prompt["content"]) for prompt in _users(store)]
    assert texts == [(kept["id"], kept["content"]) for kept in (one, three, four, two, five)]


@pytest.mark.django_db(transaction=True)
async def test_a_resume_refuses_an_edit_of_the_first_of_two_prompts_it_brought_back() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("rewriter"), store, *"abcde")
    one, two, three = _prompt("u1", "one"), _prompt("u2", _captioned("two")), _prompt("u3", "three")
    await _run(view, "r1", one)
    await _run(view, "r2", two, three, source="r1")
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", _prompt("u5", "five"), source="r2")
    brought_back, edited = _row(store), _prompt("u2", "two, edited")
    refused = await _run(view, "r5", edited, source="r4")

    assert "Message u2 was compacted out of the history this run resumes" in refused
    assert _row(store) == brought_back

    await _run(view, "r6", *brought_back[:2], edited)
    assert _users(store) == [one, edited]
    assert _row(store)[-1]["content"] == "e"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("again", [[_image()], "edited"], ids=["same", "edited"])
async def test_a_resume_refuses_a_prompt_that_failed_once_another_was_sent_after_it(
    again: Any,
) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("retrier"), store, "a", _DOWN, *"bcde")
    await _run(view, "r1", _prompt("u1", "one"))
    assert "RUN_ERROR" in await _run(view, "r2", _prompt("u2", [_image()]), source="r1")
    await _run(view, "r3", _prompt("u3", "three"), source="r2")
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", _prompt("u5", "five"), source="r3")
    brought_back = _row(store)
    refused = await _run(view, "r6", _prompt("u2", again), source="r5")

    assert "Message u2 was compacted out of the history this run resumes" in refused
    assert _row(store) == brought_back


class _Steers(AbstractCapability[Any]):
    """Enqueues a message of the host's own as each run starts."""

    async def before_run(self, ctx: Any) -> None:
        ctx.enqueue("steered")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("step", "after"), [("b", ["activity", "assistant"]), (_DOWN, [])], ids=["answered", "failed"]
)
async def test_a_message_enqueued_as_a_run_starts_comes_back_beside_its_prompt(
    step: Any, after: list[str]
) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("starter"), store, "a", step, *"cd", capabilities=[_Steers()])
    one, two, five = _prompt("u1", _captioned("one")), _prompt("u2", "two"), _prompt("u5", "five")
    await _run(view, "r1", one)
    await _run(view, "r2", two, source="r1")
    await _run(view, "r3", _prompt("u4", "another start"))
    await _run(view, "r4", five, source="r2")

    row = _row(store)
    assert _users(store) == [one, two, five]
    turn = ["user", "activity", "assistant"]
    assert [message["role"] for message in row] == [*turn, "user", *after, *turn]
    assert "steered" in str(row[1]["content"])
