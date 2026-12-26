from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    FunctionCall,
    Message,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.ui._utils import get_ui_message_id, set_ui_message_id

from django_ag_ui.agent.logged_run import logged_run
from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.agent.types.noted_run import NotedRun
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.agent.with_logged_notes import with_logged_notes
from django_ag_ui.agent.with_unsaved_notes import with_unsaved_notes
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE, MCP_APPS_ACTIVITY_TYPE


def _note(name: str, text: str = "a note") -> ActivityMessage:
    content = {"messages": [{"id": f"{name}-1", "role": "user", "content": text}]}
    kind = ENQUEUED_MESSAGES_ACTIVITY_TYPE
    return ActivityMessage(id=name, role="activity", activity_type=kind, content=content)


def _asked(call: str) -> AssistantMessage:
    made = ToolCall(id=call, function=FunctionCall(name="look", arguments="{}"))
    return AssistantMessage(id=f"m-{call}", tool_calls=[made])


def _answered(call: str) -> ToolMessage:
    return ToolMessage(id=f"r-{call}", tool_call_id=call, content="found")


def _says(text: str) -> AssistantMessage:
    return AssistantMessage(id=f"t-{text}", content=text)


def _run(name: str, *steps: Message, asks: bool = True) -> NotedRun:
    prompts = (UserMessage(id=f"p-{name}", content=name),) if asks else ()
    return NotedRun(name, prompts, steps)


def _prompt(name: str, *, run: str | None = "run") -> ModelRequest:
    request = ModelRequest.user_text_prompt(name)
    request.run_id = run
    set_ui_message_id(request, f"p-{name}")
    return request


def _calls(call: str, run: str = "run") -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart("look", {}, tool_call_id=call)], run_id=run)


def _returns(call: str, *notes: UserPromptPart, run: str | None = "run") -> ModelRequest:
    return ModelRequest(parts=[ToolReturnPart("look", "found", call), *notes], run_id=run)


def _text(text: str, run: str = "run") -> ModelResponse:
    return ModelResponse(parts=[TextPart(text)], run_id=run)


def _told(history: Sequence[ModelMessage]) -> list[str]:
    """Each part of ``history`` in short: what a mark names, a prompt's text, a call or a text."""
    return [
        str(getattr(part, "tool_call_id", None) or getattr(part, "content", None))
        for message in history
        for part in message.parts
    ]


_RUN = _run(
    "run", _asked("c1"), _answered("c1"), _note("n1"), _says("ok"), _note("n2"), _says("ok")
)


@pytest.mark.parametrize(
    ("kept", "told"),
    [
        ([_text("ok")], ["run", "n1", "n2", "ok"]),
        ([_text("ok"), _text("ok")], ["run", "n1", "ok", "n2", "ok"]),
        ([_calls("c1"), _returns("c1")], ["run", "c1", "c1", "n1", "n2"]),
        ([_calls("c1"), _returns("c1", run=None)], ["run", "c1", "c1", "n1", "n2"]),
        ([_calls("private"), _text("ok")], ["run", "n1", "n2", "private", "ok"]),
        ([_calls("c1")], ["run", "c1", "n1", "n2"]),
        ([], ["run", "n1", "n2"]),
    ],
    ids=[
        "last-answer",
        "both-answers",
        "steps",
        "no-run-named",
        "private",
        "call-alone",
        "prompt-alone",
    ],
)
def test_a_note_goes_after_what_the_run_streamed_before_it(
    kept: list[ModelMessage], told: list[str]
) -> None:
    history = [_text("before", "earlier"), _prompt("run"), *kept, _text("ok", "later")]

    noted = with_unsaved_notes(history, [_RUN], [])

    assert _told(noted) == ["before", *told, "ok"]
    marks = [m for m in noted if get_ui_message_id(m) in ("n1", "n2")]
    assert [m.metadata[Delivery.KEY] for m in marks if m.metadata] == [{"n1": None}, {"n2": None}]
    assert {m.run_id for m in marks} == {"run"}


def test_a_note_the_thread_holds_is_left_where_it_is() -> None:
    history = [_prompt("run"), _text("ok")]

    assert with_unsaved_notes(history, [_run("run", _note("n1"))], [_note("n1")]) == history


def test_the_notes_of_a_run_whose_prompt_went_to_a_later_one_go_with_its_answer() -> None:
    history = [_prompt("run"), _text("ok")]
    runs = [_run("replaced", _note("n1")), _run("run", _note("n2"))]

    assert _told(with_unsaved_notes(history, runs, [])) == ["run", "n2", "ok"]


def test_a_run_posted_no_prompt_has_its_notes_before_the_runs_since() -> None:
    history = [_text("before", "earlier"), _prompt("later", run=None), _text("ok", "later")]
    runs = [_run("gone", _note("n1"), asks=False), _run("later", _note("n2"))]

    assert _told(with_unsaved_notes(history, runs, [])) == ["before", "n1", "later", "n2", "ok"]
    assert _told(with_unsaved_notes(history, runs[:1], [])) == ["before", "later", "ok", "n1"]


def test_a_result_the_next_run_took_over_whole_has_the_note_after_it() -> None:
    history = [_prompt("run"), _calls("c1"), _returns("c1", run="later"), _text("done", "later")]
    run = _run("run", _asked("c1"), _answered("c1"), _note("n1"))

    out = with_unsaved_notes(history, [run], [])

    assert _told(out) == ["run", "c1", "c1", "n1", "done"]
    assert all(message.parts for message in out)


def test_a_call_whose_result_a_later_run_streamed_stays_with_its_text() -> None:
    asked = ModelResponse(parts=[TextPart("wait"), *_calls("c1").parts], run_id="before")
    run = _run("run", _answered("c1"), _note("n1"), asks=False)

    out = with_unsaved_notes([_prompt("before"), asked, _returns("c1")], [run], [])

    assert out[1] == asked


def test_what_the_history_kept_of_a_note_is_replaced_by_the_whole_one() -> None:
    lost, held = UserPromptPart("a note"), UserPromptPart("held")
    step = _returns("c1", lost, held)
    step.metadata = {
        Delivery.KEY: {"n1": [Delivery.told(lost)], "n3": [Delivery.told(held)]},
        "kept": True,
    }

    noted = with_unsaved_notes([_prompt("run"), _calls("c1"), step], [_RUN], [])

    assert _told(noted) == ["run", "c1", "c1", "held", "n1", "n2"]
    assert noted[2].metadata == {Delivery.KEY: {"n3": [Delivery.told(held)]}, "kept": True}


@pytest.mark.parametrize("run", ["run", None])
def test_a_note_an_unmarked_history_holds_as_a_prompt_is_stored_once(run: str | None) -> None:
    unmarked = [_calls("c1"), _returns("c1", UserPromptPart("a note"), run=run)]

    noted = with_unsaved_notes([_prompt("run"), *unmarked], [_RUN], [])

    assert _told(noted) == ["run", "c1", "c1", "n1", "n2"]


def test_a_note_of_the_thread_that_reads_like_a_lost_one_stays() -> None:
    held = ModelRequest(parts=[UserPromptPart("a note")], run_id="run")
    held.metadata = {Delivery.KEY: {"n3": None}}
    run = _run("run", _note("n3"), _note("n1"))

    noted = with_unsaved_notes([_prompt("run"), held], [run], [_note("n3")])

    assert sorted(_told(noted)) == ["a note", "n1", "run"]


def test_a_run_whose_prompt_is_gone_is_found_by_what_it_did() -> None:
    history = [_text("before", "earlier"), _calls("c1"), _returns("c1"), _text("ok", "later")]

    assert _told(with_unsaved_notes(history, [_RUN], [])) == [
        *("before", "c1", "c1", "n1", "n2"),
        "ok",
    ]


def test_a_prompt_that_reads_like_a_note_stays() -> None:
    typed, earlier = _prompt("a note"), ModelRequest.user_text_prompt("a note")
    earlier.run_id = "earlier"
    other = ModelRequest(parts=[UserPromptPart(["another"])], run_id="a note")

    noted = with_unsaved_notes([earlier, typed, other], [_run("a note", _note("n1"))], [])

    assert _told(noted) == ["a note", "a note", "n1", "['another']"]


def _event(kind: str, **fields: Any) -> dict[str, Any]:
    return {"type": kind, **fields}


def _sent(name: str, *contents: Any) -> dict[str, Any]:
    messages = [{"id": f"{name}-1", "role": "user", "content": content} for content in contents]
    return _event(
        "ACTIVITY_SNAPSHOT",
        messageId=name,
        activityType=ENQUEUED_MESSAGES_ACTIVITY_TYPE,
        content={"messages": messages},
    )


_IMAGE = {"type": "image", "source": {"type": "data", "value": "aGk=", "mimeType": "image/png"}}


def test_a_log_tells_what_the_run_streamed_and_its_notes() -> None:
    run = UnsavedRun("run", ())
    chart = _event(
        "ACTIVITY_SNAPSHOT",
        messageId="chart",
        activityType=MCP_APPS_ACTIVITY_TYPE,
        content={"a": 1},
    )
    events = [
        # As a log holds it, without the empty state that the type requires.
        _event("RUN_STARTED", threadId="t1", runId="run", input={"threadId": "t1"}),
        _event("STATE_SNAPSHOT"),
        _event("TOOL_CALL_START", toolCallId="c1", toolCallName="look"),
        _event("TOOL_CALL_END", toolCallId="c1"),
        _event("TOOL_CALL_RESULT", messageId="r1", toolCallId="c1", content="found"),
        chart,
    ]

    noted = logged_run(run, [*events, _sent("n1", "a note")])

    assert isinstance(noted, NotedRun)
    assert [step.role for step in noted.steps] == ["assistant", "tool", "activity"]
    assert [note.id for note in noted.notes] == ["n1"]
    assert logged_run(run, events) is run


def test_a_note_that_was_only_bytes_is_not_stored() -> None:
    text = {"type": "text", "text": "look"}
    run = UnsavedRun("run", ())

    noted = logged_run(run, [_sent("n1", [_IMAGE, text]), _sent("n2", [_IMAGE])])

    assert isinstance(noted, NotedRun)
    assert "aGk=" not in str(noted)
    assert "look" in str(noted.notes[0])


def test_a_note_is_stored_as_the_log_holds_it_unless_the_thread_does() -> None:
    kept = UserMessage(id="made-up", content="part", metadata={Delivery.KEY: Delivery("n1")})
    run = _run("run", _note("n1", "the whole"))

    assert with_logged_notes([kept], [run], []) == [_note("n1", "the whole")]
    assert with_logged_notes([_note("n1", "cleaned")], [run], [_note("n1", "cleaned")]) == [
        _note("n1", "cleaned")
    ]
