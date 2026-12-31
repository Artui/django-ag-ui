from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, replace
from typing import Any

import pytest
from ag_ui.core import AssistantMessage, Message, UserMessage
from pydantic_ai.messages import (
    BinaryContent,
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaThinkingPart, FunctionModel

from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.with_host_changes import with_host_changes
from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.types.host_change import HostChange
from tests.agent.test_a_resume_that_answers_an_open_call import (
    _APPROVED,
    _PURGE,
    _exchange,
    _held,
    _Purges,
)
from tests.agent.test_agui_view import _registry
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

_CALL, _RESULT = ToolCallPart("note", {}, "c1"), ToolReturnPart("note", "noted", "c1")
_SUMMARY = CompactionPart(content="Summary: A0")
_PICTURE = BinaryContent(b"png", media_type="image/png")


def _asks(*names: str, ahead: Sequence[Any] = (), text: Any = None) -> ModelRequest:
    """A request made of the prompts ``names``, recorded as a run records it."""
    parts = [UserPromptPart(text or name) for name in names]
    held = [asdict(ClientPrompt.of(part, name)) for part, name in zip(parts, names, strict=True)]
    return ModelRequest(parts=[*ahead, *parts], metadata={ClientPrompt.KEY: held})


def _says(*parts: Any) -> ModelResponse:
    return ModelResponse(parts=[TextPart(one) if isinstance(one, str) else one for one in parts])


def _change(name: str, was: str, now: str | None = None, after: str | None = "u0") -> HostChange:
    kind = UserMessage if name.startswith("u") else AssistantMessage
    digest = message_digest(kind(id=name, content=was))
    assert digest is not None
    return HostChange(name, (digest,), now, after)


def _load(message: Message) -> UserPromptPart:
    return UserPromptPart(str(message.content))


def _made(
    history: Sequence[ModelMessage], *changes: HostChange, row: Sequence[Message] = ()
) -> tuple[list[list[Any]], bool]:
    left, unsure = with_host_changes(history, changes, row, _load)
    return [[getattr(p, "content", None) or p.tool_call_id for p in m.parts] for m in left], unsure


_A0 = _change("a0", "A0")


@pytest.mark.parametrize(
    ("answer", "left"),
    [
        ([ThinkingPart("why"), "A0"], []),
        ([ThinkingPart("why"), "A0", _CALL], ["why", "c1"]),
        (["A0", "more"], ["more"]),
        (["A", "0"], []),
        (["A", _CALL, "0"], ["c1"]),
        (["first", "A", "0"], ["first"]),
    ],
    ids=["reasoning", "with-a-call", "one-of-two", "joined", "around-a-call", "the-last-two"],
)
def test_a_deleted_answer_leaves_only_what_belongs_to_a_call(
    answer: list[Any], left: list[Any]
) -> None:
    made, unsure = _made([_asks("u0"), _says(*answer), ModelRequest(parts=[_RESULT])], _A0)

    assert (made, unsure) == ([["u0"], *([left] if left else []), ["noted"]], False)


def test_an_answer_of_another_turn_is_taken_where_its_own_has_none() -> None:
    history = [_asks("u0"), _says("A0"), _asks("u1"), _says("A0"), _asks("u2"), _says("A2")]

    assert _made(history, replace(_A0, after="gone"))[0] == [["u0"], ["A0"], ["u1"], ["u2"], ["A2"]]


def test_one_of_two_answers_of_a_turn_goes_where_the_row_still_has_the_other() -> None:
    row = [UserMessage(id="u0", content="u0"), AssistantMessage(id="a1", content="A0")]

    made, unsure = with_host_changes(
        [_asks("u0"), _says("A0"), _says("A0")], [_A0], row, lambda _: None
    )

    assert [part.content for m in made for part in m.parts] == ["u0", "A0"]
    assert not unsure


def test_each_of_two_deleted_answers_that_say_the_same_is_taken_out_once() -> None:
    history = [_asks("u0"), _says("A0"), _says("A0"), _says("A0")]

    assert _made(history, _A0, _change("a1", "A0"))[0] == [["u0"], ["A0"]]


@pytest.mark.parametrize(
    ("history", "change", "unsure"),
    [
        ([_asks("u0"), _says("B")], _A0, True),
        ([_asks("u1"), _says("B")], _A0, False),
        ([_asks("u1"), _says("B")], _change("u0", "u0"), False),
        ([_asks("", text="u0"), _says("B")], _change("u0", "u0"), True),
        ([_asks("u1", ahead=[_SUMMARY]), _says("B")], _change("u0", "u0"), True),
        ([_asks("u1", ahead=[_SUMMARY]), _says("B")], _A0, True),
        ([_asks("u0", ahead=[_SUMMARY]), _says("A0")], _change("u0", "u0"), True),
        ([_asks("u1", ahead=[_SUMMARY]), _asks("u0"), _says("A0")], _change("u0", "u0"), False),
        ([_asks("u1", ahead=[_SUMMARY]), _asks("u0"), _says("A0")], _A0, False),
        ([_asks("u0"), _says("A0"), _asks("u1", ahead=[_SUMMARY])], _A0, True),
    ],
    ids=[
        "its-turn-has-another-answer",
        "its-turn-was-dropped",
        "the-prompt-was-dropped",
        "a-prompt-with-no-name",
        "a-summary-and-no-prompt",
        "a-summary-and-no-answer",
        "beside-a-summary",
        "a-prompt-after-a-summary",
        "an-answer-after-a-summary",
        "an-answer-ahead-of-a-summary",
    ],
)
def test_the_history_is_unsure_only_where_it_may_still_tell_the_old_text(
    history: list[ModelMessage], change: HostChange, unsure: bool
) -> None:
    assert _made(history, change)[1] is unsure


def test_a_copy_that_a_compaction_kept_may_have_told_its_summary_of_the_prompt() -> None:
    mark = {"pydantic-ai-harness.compaction.kept-user-message.v1": True}
    history = [ModelRequest(parts=[_SUMMARY]), _asks("u0", text=[TextContent("u0", metadata=mark)])]

    assert _made(history, _change("u0", "u0")) == ([["Summary: A0"]], True)


def test_every_copy_of_a_changed_prompt_is_changed() -> None:
    history = [_asks("u0"), _asks("u0", "u1"), _says("A0")]

    assert _made(history, _change("u0", "u0")) == ([["u1"], ["A0"]], False)
    row = [UserMessage(id="u0", content="new")]
    assert _made(history, _change("u0", "u0", "x"), row=row)[0] == [["new"], ["new", "u1"], ["A0"]]


def test_a_request_records_the_text_and_the_prompts_it_was_left_with() -> None:
    row = [UserMessage(id="u0", content="new")]
    changes = [_change("u0", "u0", "x"), _change("u1", "u1")]

    ((left,), _) = with_host_changes([_asks("u0", "u1")], changes, row, _load)

    held = asdict(ClientPrompt.of(UserPromptPart("new"), "u0"))
    assert (left.metadata or {})[ClientPrompt.KEY] == [held]


@pytest.mark.parametrize("held", [[], [_PICTURE]], ids=["row-without-bytes", "row-with-bytes"])
def test_a_reworded_prompt_holds_its_picture_once(held: list[Any]) -> None:
    row = [UserMessage(id="u0", content="new")]
    said = UserPromptPart(["new", *held])

    (left, _) = with_host_changes(
        [_asks("u0", text=["u0", _PICTURE])], [_change("u0", "u0", "x")], row, lambda _: said
    )

    assert left[0].parts[0].content == ["new", _PICTURE]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("compacts", [False, True], ids=["whole", "summed-up"])
@pytest.mark.parametrize("text", [None, "redacted"], ids=["deleted", "reworded"])
async def test_a_call_that_waits_is_answered_after_a_host_changed_its_prompt(
    text: str | None, compacts: bool
) -> None:
    thread = await _held(_PURGE, compacts=compacts)
    held = thread.store.rows["t1"]
    left = [{**m, "content": text} if m["id"] == "u1" else m for m in held.messages]
    left = [m for m in left if m["id"] != "u1" or text is not None]
    thread.store.rows["t1"] = replace(held, messages=left)

    frames = await thread.post("second", answers=[_APPROVED], source="first")

    assert (frames[-1]["type"], thread.ran) == ("RUN_FINISHED", ["old"])
    assert _exchange(thread.seen[-1]) == [
        ("call", "c-purge", {"target": "old"}),
        ("result", "c-purge", "purged old"),
    ]
    sent = str([message.parts for message in thread.seen[-1]])
    assert ("purge it" in sent, "redacted" in sent) == (False, text is not None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("text", [None, "redacted"], ids=["deleted", "reworded"])
async def test_a_call_that_waits_after_a_summary_is_read_once_with_what_was_said(
    text: str | None,
) -> None:
    thread = _Purges(await _user_named("approver"), _PURGE, compacts=True)
    thread.script.insert(1, [("look", {}, "c-again")])
    stream = thread._stream

    async def speaks(messages: list[ModelMessage], info: Any) -> Any:
        if len(thread.seen) == 2:
            yield {7: DeltaThinkingPart(content="why")}
            yield "I will purge"
        async for step in stream(messages, info):
            yield step if isinstance(step, dict) or len(thread.seen) > 3 else ""

    thread.view = DjangoAGUIView(
        _registry(), **{**thread.options, "model": FunctionModel(stream_function=speaks)}
    )
    await thread.post("first", _user("u1", "purge it"))
    assert "SUMMARY" in str(thread.seen[-1])
    held = thread.store.rows["t1"]
    left = [{**m, "content": text} if m["id"] == "u1" else m for m in held.messages]
    left = [m for m in left if m["id"] != "u1" or text is not None]
    thread.store.rows["t1"] = replace(held, messages=left)
    thread.view = DjangoAGUIView(
        _registry(),
        **{**thread.options, "model": thread.view._model, "capabilities": []},
    )

    await thread.post("second", answers=[_APPROVED], source="first")

    sent = [part for message in thread.seen[-1] for part in message.parts]
    assert [p.content for p in sent if isinstance(p, TextPart) and p.content] == ["I will purge"]
    calls = [p.tool_call_id for p in sent if isinstance(p, ToolCallPart)]
    # The row is read without the finished calls that no prompt led to.
    assert calls == (["c-purge"] if text is None else ["c-look", "c-again", "c-purge"])
    assert [p.content for p in sent if isinstance(p, ThinkingPart)] == ["why"]
    assert calls == [p.tool_call_id for p in sent if isinstance(p, ToolReturnPart)]
    asked = [p.content for p in sent if isinstance(p, UserPromptPart)]
    assert asked == ([] if text is None else [text])
    assert "SUMMARY" not in str(sent)
