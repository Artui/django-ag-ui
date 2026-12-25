from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import BinaryContent, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import _body, _row, _user_named

_PNG, _OTHER_PNG = "aGkK", "Ym9v"
_NOTE = {0: DeltaToolCall(name="note", json_args="{}", tool_call_id="c1")}
_SEND = {0: DeltaToolCall(name="send", json_args="{}", tool_call_id="c2")}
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

    @toolset.tool
    def send(ctx: RunContext[Any]) -> str:
        ctx.enqueue("again")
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
async def test_a_message_a_tool_enqueued_is_not_taken_for_the_prompt_that_reads_the_same() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("steered"), store, "a", _SEND, _DOWN, *"bcd")
    one, two, again = _prompt("u1", "one"), _prompt("u2", "two"), _prompt("u3", "again")
    await _run(view, "r1", one)
    assert "RUN_ERROR" in await _run(view, "r2", two, source="r1")
    await _run(view, "r3", again, source="r2")
    await _run(view, "r4", _prompt("u4", "branch"), source="r1")
    await _run(view, "r5", five := _prompt("u5", "five"), source="r3")

    assert _users(store) == [one, two, again, five]
    (sent,) = [message for message in _row(store) if message["role"] == "activity"]
    assert [entry["content"] for entry in sent["content"]["messages"]] == ["again"]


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
async def test_a_prompt_nothing_tells_from_what_a_host_added_is_not_dropped() -> None:
    def rewrites_and_adds(parts: Any) -> Any:
        return [parts[0], _shouted(parts[1]), UserPromptPart("Today is a Monday.")]

    kept = await _rewritten(rewrites_and_adds, _LOOK, _prompt("u3", _captioned("three")))

    assert [message["content"] for message in kept] == [
        _LOOK["content"],
        [{"type": "text", "text": "THREE"}],
        "Today is a Monday.",
    ]
