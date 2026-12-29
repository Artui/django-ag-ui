from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from ag_ui.core import ActivityMessage, ActivitySnapshotEvent, ToolMessage, UserMessage
from django.test import RequestFactory, override_settings
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import Agent, BinaryImage, FunctionToolset, RunContext
from pydantic_ai.messages import (
    Citation,
    EnqueuedMessagesEvent,
    FilePart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextContent,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
    WebCitationSource,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.ui.ag_ui._utils import ENQUEUED_MESSAGES_ACTIVITY_TYPE as UPSTREAM_TYPE

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter, _dump_settings
from django_ag_ui.agent.prompt_metadata import stamp_enqueued_content
from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from django_ag_ui.persistence.threads_view import ThreadsView
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import _body, _user_named
from tests.agent.test_resumed_history_through_the_view import _frames as _decoded
from tests.agent.test_stored_ids_match_the_stream import (
    USER_TURN,
    _after_a_tool_return,
    _assert_unique,
    _ids,
    _new,
    _run,
    _session,
    _Store,
)
from tests.stored_messages import without_saved_run


def _nudging_agent(nudge: Any, *, seen: list[list[Any]] | None = None) -> Agent[None, Any]:
    async def stream_fn(messages: list, info: Any) -> Any:
        if seen is not None:
            seen.append(messages)
        if _after_a_tool_return(messages):
            yield "noted"
            return
        if not isinstance(messages[-1].parts[-1], UserPromptPart) or len(messages) > 1:
            yield "again"
            return
        yield {0: DeltaToolCall(name="nudge", json_args="{}", tool_call_id="c1")}

    agent: Agent[None, Any] = Agent(FunctionModel(stream_function=stream_fn))
    agent.tool(nudge, name="nudge")
    return agent


def _deliveries(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        frame
        for frame in frames
        if frame["type"] == "ACTIVITY_SNAPSHOT" and frame["activityType"] == UPSTREAM_TYPE
    ]


def test_the_activity_type_is_the_one_pydantic_ai_streams() -> None:
    assert ENQUEUED_MESSAGES_ACTIVITY_TYPE == UPSTREAM_TYPE


async def test_a_delivery_beside_a_tool_return_is_stored_as_the_activity_it_streamed() -> None:
    def nudge(ctx: RunContext[Any]) -> str:
        ctx.enqueue("a note from the tool")
        return "ok"

    store = _Store()

    frames = await _run(_session(_nudging_agent(nudge), store))

    (delivery,) = _deliveries(frames)
    conversation = store.saved[-1]
    stored = _new(conversation, after=1)
    assert [m["role"] for m in stored] == ["assistant", "tool", "activity", "assistant"]
    assert stored[2] == {
        "id": delivery["messageId"],
        "role": "activity",
        "activityType": UPSTREAM_TYPE,
        "content": delivery["content"],
    }
    _assert_unique(conversation)


async def test_deliveries_of_their_own_keep_the_enqueue_ids_after_a_priority_change() -> None:
    enqueued: list[str | None] = []

    def nudge(ctx: RunContext[Any]) -> str:
        enqueued.append(ctx.enqueue("idle note", priority="when_idle"))
        enqueued.append(moved := ctx.enqueue("moved note"))
        assert moved is not None and ctx.set_enqueue_priority(moved, "when_idle")
        dropped = ctx.enqueue("dropped note", priority="when_idle")
        assert dropped is not None and ctx.dequeue(dropped)
        return "ok"

    store = _Store()

    frames = await _run(_session(_nudging_agent(nudge), store))

    assert [frame["messageId"] for frame in _deliveries(frames)] == enqueued
    conversation = store.saved[-1]
    stored = _new(conversation, after=1)
    assert [m["id"] for m in stored if m["role"] == "activity"] == enqueued
    assert [m["role"] for m in stored].count("user") == 0
    assert "dropped note" not in str(conversation.messages)


async def test_a_delivery_posted_back_reaches_the_model_once_and_is_stored_once() -> None:
    def nudge(ctx: RunContext[Any]) -> str:
        ctx.enqueue("a note from the tool")
        return "ok"

    store = _Store()
    await _run(_session(_nudging_agent(nudge), store))
    first = store.saved[-1].messages
    seen: list[list[Any]] = []

    await _run(
        _session(
            _nudging_agent(nudge, seen=seen),
            store,
            messages=[*first, {"id": "u2", "role": "user", "content": "and now?"}],
        )
    )

    prompts = [
        part.content
        for message in seen[0]
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]
    assert prompts.count("a note from the tool") == 1
    second = store.saved[-1].messages
    assert [m["id"] for m in second if m["role"] == "activity"] == [
        m["id"] for m in first if m["role"] == "activity"
    ]
    _assert_unique(store.saved[-1])
    assert USER_TURN in second


async def test_a_delivery_survives_the_next_turn_a_client_posts_without_it() -> None:
    def nudge(ctx: RunContext[Any]) -> str:
        ctx.enqueue("a note from the tool")
        return "ok"

    store = _Store()
    await _run(_session(_nudging_agent(nudge), store))
    first = store.saved[-1].messages
    posted = [m for m in first if m["role"] != "activity"]

    await _run(
        _session(
            _nudging_agent(nudge),
            store,
            messages=[*posted, {"id": "u2", "role": "user", "content": "and now?"}],
            stored=first,
        )
    )

    (delivery,) = [m for m in first if m["role"] == "activity"]
    second = store.saved[-1].messages
    assert second[: len(first)] == first
    assert delivery in second
    _assert_unique(store.saved[-1])


_PNG = BinaryImage(data=b"\x89PNG\r\n\x1a\nfake", media_type="image/png")
_END = ModelRequest(parts=[UserPromptPart(content="request part")])
_CITED = TextPart(
    "handed-on text",
    citations=[Citation(sources=[WebCitationSource(url="https://example.com/x", title="X")])],
)


async def _helper_answer(*parts: Any) -> list[ModelMessage]:
    """A second agent's real response, which a model run records a ``model_id`` on."""
    model = FunctionModel(
        lambda messages, info: ModelResponse(parts=list(parts)),
        profile=ModelProfile(supports_image_output=True),
    )
    result = await Agent(model, output_type=[str, BinaryImage]).run("help")
    response = result.all_messages()[-1]
    assert isinstance(response, ModelResponse)
    assert response.model_id
    return [response, _END]


def _built(*parts: Any) -> list[ModelMessage]:
    """A response the host built itself, which carries no ``model_id``."""
    return [ModelResponse(parts=list(parts)), _END]


def _failed_look() -> list[ModelMessage]:
    call = ToolCallPart("look", {}, tool_call_id="h1")
    result = ToolReturnPart("look", "no luck", tool_call_id="h1", outcome="failed")
    return [ModelResponse(parts=[call]), ModelRequest(parts=[result])]


def _handing_on(*deliveries: list[ModelMessage]) -> Agent[None, Any]:
    def nudge(ctx: RunContext[Any]) -> str:
        for messages in deliveries:
            ctx.enqueue(*messages)
        return "ok"

    return _nudging_agent(nudge)


def _activity(frame: dict[str, Any]) -> dict[str, Any]:
    """The message a client holds for a streamed delivery."""
    return {
        "id": frame["messageId"],
        "role": "activity",
        "activityType": UPSTREAM_TYPE,
        "content": frame["content"],
    }


def _entries(content: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """Each delivered message's role, or activity type, and its metadata keys."""
    return [
        (entry.get("activityType", entry["role"]), sorted(entry.get("metadata") or {}))
        for entry in content["messages"]
    ]


@pytest.mark.parametrize(
    ("preserve", "parts", "helper", "expected"),
    [
        pytest.param(
            False,
            [TextPart("handed-on text")],
            True,
            [("assistant", ["model_id"]), ("user", [])],
            id="text-from-a-model",
        ),
        pytest.param(
            True,
            [TextPart("handed-on text"), FilePart(_PNG)],
            True,
            [("assistant", ["model_id"]), ("pydantic_ai_file", []), ("user", [])],
            id="text-and-a-file",
        ),
        pytest.param(
            False,
            [_CITED],
            False,
            [("assistant", ["citations"]), ("user", [])],
            id="cited-text",
        ),
        pytest.param(
            False,
            [TextPart("first"), FilePart(_PNG), TextPart("second")],
            False,
            [("assistant", []), ("assistant", []), ("user", [])],
            id="text-file-text-without-file-data",
        ),
        pytest.param(
            False,
            None,
            False,
            [("assistant", []), ("tool", ["outcome"])],
            id="failed-tool-result",
        ),
    ],
)
async def test_a_handed_on_answer_is_stored_as_the_activity_it_streamed(
    preserve: bool,
    parts: list[Any] | None,
    helper: bool,
    expected: list[tuple[str, list[str]]],
) -> None:
    if parts is None:
        messages = _failed_look()
    elif helper:
        messages = await _helper_answer(*parts)
    else:
        messages = _built(*parts)
    store = _Store()

    with override_settings(DJANGO_AG_UI={"PRESERVE_FILE_DATA": preserve}):
        frames = await _run(_session(_handing_on(messages), store))

    (delivery,) = _deliveries(frames)
    conversation = store.saved[-1]
    stored = _new(conversation, after=1)
    assert [m["role"] for m in stored] == ["assistant", "tool", "activity", "assistant"]
    assert stored[2] == _activity(delivery)
    assert _entries(delivery["content"]) == expected
    assert stored[3]["id"] == _ids(frames, "TEXT_MESSAGE_START")[-1]
    _assert_unique(conversation)


async def test_a_note_beside_a_handed_on_answer_stays_an_activity_of_its_own() -> None:
    answer = await _helper_answer(TextPart("handed-on text"))
    note: list[Any] = ["just a note"]
    store = _Store()

    frames = await _run(_session(_handing_on(note, answer), store))

    deliveries = _deliveries(frames)
    conversation = store.saved[-1]
    stored = _new(conversation, after=1)
    assert [m["role"] for m in stored] == ["assistant", "tool", "activity", "activity", "assistant"]
    assert stored[2:4] == [_activity(delivery) for delivery in deliveries]
    assert stored[4]["id"] == _ids(frames, "TEXT_MESSAGE_START")[-1]


async def test_a_handed_on_answer_survives_the_next_turn_from_the_open_tab() -> None:
    answer = await _helper_answer(TextPart("handed-on text"))
    store = _Store()
    frames = await _run(_session(_handing_on(answer), store))
    first = store.saved[-1].messages
    # The open tab posts the ids it streamed, and ``@ag-ui/client`` leaves activities out.
    (result,) = [f for f in frames if f["type"] == "TOOL_CALL_RESULT"]
    (call,) = [f for f in frames if f["type"] == "TOOL_CALL_START"]
    live = [
        USER_TURN,
        {
            "id": call["parentMessageId"],
            "role": "assistant",
            "toolCalls": [
                {"id": "c1", "type": "function", "function": {"name": "nudge", "arguments": "{}"}}
            ],
        },
        {"id": result["messageId"], "role": "tool", "toolCallId": "c1", "content": "ok"},
        {"id": _ids(frames, "TEXT_MESSAGE_START")[-1], "role": "assistant", "content": "noted"},
        {"id": "u2", "role": "user", "content": "and now?"},
    ]

    await _run(_session(_handing_on(), store, messages=live, stored=first))

    second = store.saved[-1].messages
    (delivery,) = _deliveries(frames)
    assert "handed-on text" in json.dumps(second)
    assert _activity(delivery) in second
    assert [m["id"] for m in second[: len(first)]] == [m["id"] for m in first]
    _assert_unique(store.saved[-1])


@pytest.mark.django_db(transaction=True)
async def test_a_run_resumed_from_a_snapshot_keeps_one_copy_of_the_delivery() -> None:
    async def nudge(ctx: RunContext[Any]) -> str:
        ctx.enqueue(*await _helper_answer(TextPart("handed-on text")))
        return "ok"

    async def stream_fn(messages: list, info: Any) -> Any:
        last = messages[-1].parts[-1]
        if isinstance(last, UserPromptPart) and last.content == "go":
            yield {0: DeltaToolCall(name="nudge", json_args="{}", tool_call_id="c1")}
        else:
            yield "noted"

    tools: FunctionToolset[Any] = FunctionToolset()
    tools.tool(nudge)
    store = _ThreadStore()
    user = await _user_named("resumer-of-a-delivery")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream_fn),
        toolsets=[tools],
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
    )
    go = {"id": "u1", "role": "user", "content": "go"}
    ran = await _drain(await view(_post(_body([go], run_id="r1"))))
    first = without_saved_run(store.rows["t1"].messages)
    follow = {"id": "u2", "role": "user", "content": "and now?"}

    await _drain(await view(_post(_body([follow], run_id="r2")), resume_from="r1"))

    row = without_saved_run(store.rows["t1"].messages)
    (delivery,) = _deliveries(_decoded(ran))
    assert _activity(delivery) in row
    assert row[: len(first)] == first
    assert json.dumps(row).count("handed-on text") == 1


@pytest.mark.parametrize("visibility", ["private", "redacted"])
async def test_a_delivery_tells_the_client_nothing_hidden_or_of_a_system_prompt(
    visibility: str,
) -> None:
    call = ToolCallPart("look", {"q": "asked"}, tool_call_id="h1", ui_visibility=visibility)
    result = ToolReturnPart("look", "kept-back", tool_call_id="h1", outcome="failed")
    delivery_of = [
        ModelResponse(parts=[call, TextPart("shown")], model_name="helper"),
        ModelRequest(
            parts=[result, SystemPromptPart("operator-only"), UserPromptPart("request part")]
        ),
    ]
    store = _Store()

    frames = await _run(_session(_handing_on(delivery_of), store))

    (delivery,) = _deliveries(frames)
    streamed = json.dumps(delivery["content"])
    assert "shown" in streamed
    assert "operator-only" not in streamed
    assert "kept-back" not in streamed
    assert ("asked" in streamed) is (visibility == "redacted")


async def test_a_delivery_leaves_out_a_tool_the_adapter_keeps_private_by_default() -> None:
    delivered = [ModelResponse(parts=[ToolCallPart("look", {"q": "asked"}), TextPart("shown")])]
    adapter = OutcomeAGUIAdapter(
        Agent(), _session(Agent(), _Store())._run_input, default_ui_visibility="private"
    )

    async def events() -> Any:
        yield EnqueuedMessagesEvent(messages=delivered, enqueue_id="e1")

    frames = [event async for event in adapter.transform_stream(events())]

    (delivery,) = [frame for frame in frames if isinstance(frame, ActivitySnapshotEvent)]
    assert "shown" in json.dumps(delivery.content)
    assert "asked" not in json.dumps(delivery.content)


async def _read_thread(store: _ThreadStore) -> str:
    """The body ``GET threads/t1/`` answers."""
    view = ThreadsView(store, require_authenticated=False, csrf_exempt=True)
    response = await view(RequestFactory().get("/agent/threads/t1/"), "t1")
    assert response.status_code == 200
    return response.content.decode()


_STEERING = "operator-only steering"


async def test_an_enqueued_system_prompt_is_neither_stored_nor_read_back() -> None:
    def nudge(ctx: RunContext[Any]) -> str:
        ctx.enqueue(ModelRequest(parts=[SystemPromptPart(_STEERING)]))
        return "ok"

    store = _ThreadStore()
    seen: list[list[Any]] = []

    frames = await _run(_session(_nudging_agent(nudge, seen=seen), store))

    assert _STEERING in str(seen[-1])
    assert _STEERING not in json.dumps(frames)
    row = without_saved_run(store.rows["t1"].messages)
    assert [m["role"] for m in row] == ["user", "assistant", "tool", "assistant"]
    assert _STEERING not in json.dumps(row)
    assert _STEERING not in await _read_thread(store)


async def test_an_agent_s_own_system_prompt_in_a_resumed_history_is_not_stored() -> None:
    history = [
        ModelRequest(parts=[SystemPromptPart(_STEERING), UserPromptPart("earlier")]),
        ModelResponse(parts=[TextPart("answered")]),
    ]
    seen: list[list[Any]] = []

    async def stream_fn(messages: list, info: Any) -> Any:
        seen.append(messages)
        yield "noted"

    agent: Agent[None, Any] = Agent(
        FunctionModel(stream_function=stream_fn), system_prompt=_STEERING
    )
    store = _Store()

    await _run(_session(agent, store, message_history=history))

    assert _STEERING in str(seen[0])
    conversation = store.saved[-1]
    assert "earlier" in [m.get("content") for m in conversation.messages]
    assert _STEERING not in json.dumps(conversation.messages)


@pytest.mark.parametrize(
    ("mode", "roles"),
    [("server", ["user", "user"]), ("client", ["user", "system", "user"])],
)
async def test_a_delivery_around_a_system_prompt_is_stored_as_the_activity_it_streamed(
    mode: str, roles: list[str]
) -> None:
    def nudge(ctx: RunContext[Any]) -> str:
        parts = [UserPromptPart("before"), SystemPromptPart(_STEERING), UserPromptPart("after")]
        ctx.enqueue(ModelRequest(parts=parts))
        return "ok"

    store = _Store()

    with override_settings(DJANGO_AG_UI={"MANAGE_SYSTEM_PROMPT": mode}):
        frames = await _run(_session(_nudging_agent(nudge), store))

    (delivery,) = _deliveries(frames)
    assert [entry["role"] for entry in delivery["content"]["messages"]] == roles
    conversation = store.saved[-1]
    stored = _new(conversation, after=1)
    assert [m["role"] for m in stored] == ["assistant", "tool", "activity", "assistant"]
    assert stored[2] == _activity(delivery)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "row_kept", [pytest.param(True, id="row-kept"), pytest.param(False, id="row-deleted")]
)
async def test_a_resume_hands_the_model_an_enqueued_system_prompt_it_does_not_store(
    row_kept: bool,
) -> None:
    def nudge(ctx: RunContext[Any]) -> str:
        ctx.enqueue(ModelRequest(parts=[SystemPromptPart(_STEERING)]))
        return "ok"

    seen: list[list[Any]] = []

    async def stream_fn(messages: list, info: Any) -> Any:
        seen.append(messages)
        last = messages[-1].parts[-1]
        if isinstance(last, UserPromptPart) and last.content == "go":
            yield {0: DeltaToolCall(name="nudge", json_args="{}", tool_call_id="c1")}
        else:
            yield "noted"

    tools: FunctionToolset[Any] = FunctionToolset()
    tools.tool(nudge)
    store = _ThreadStore()
    user = await _user_named("resumer-of-a-steered-run")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream_fn),
        toolsets=[tools],
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
    )
    go = {"id": "u1", "role": "user", "content": "go"}
    await _drain(await view(_post(_body([go], run_id="r1"))))
    follow = {"id": "u2", "role": "user", "content": "and now?"}
    seen.clear()
    if not row_kept:
        # With no row to merge into, the whole stored copy is dumped from the snapshot.
        store.rows.clear()

    await _drain(await view(_post(_body([follow], run_id="r2")), resume_from="r1"))

    assert _STEERING in str(seen[0])
    row = store.rows["t1"].messages
    assert "go" in [m.get("content") for m in row]
    assert _STEERING not in json.dumps(row)
    assert _STEERING not in await _read_thread(store)


def test_a_stream_without_a_default_tool_visibility_hands_the_dump_none() -> None:
    older = SimpleNamespace(ag_ui_version="1.0.0", preserve_file_data=True)

    assert _dump_settings(older) == {"ag_ui_version": "1.0.0", "preserve_file_data": True}


def test_the_released_stamping_of_a_delivery_s_content_still_marks_its_user_entries() -> None:
    marked = UserPromptPart(content=[TextContent(content="woke", metadata={"source": "wake"})])
    prompts = [ModelRequest(parts=[marked, UserPromptPart("plain")])]
    plain = {"role": "user", "content": "plain"}
    answer = {"role": "assistant", "content": "answer"}
    content = {"messages": [answer, {"role": "user", "content": "woke"}, plain]}

    stamped = stamp_enqueued_content(prompts, content)

    woken = {"role": "user", "content": "woke", "metadata": {"source": "wake"}}
    assert stamped == {"messages": [answer, woken, plain]}


def _delivered(transcript: RunTranscript, message_id: str, *texts: str) -> None:
    transcript.add(
        ActivitySnapshotEvent(
            message_id=message_id,
            activity_type=UPSTREAM_TYPE,
            content={
                "messages": [
                    {"id": f"{message_id}-{i}", "role": "user", "content": text}
                    for i, text in enumerate(texts)
                ]
            },
        )
    )


def _user(message_id: str, text: str) -> UserMessage:
    return UserMessage(id=message_id, role="user", content=text)


def test_a_delivery_takes_the_dumped_messages_it_holds_in_one_activity() -> None:
    transcript = RunTranscript()
    _delivered(transcript, "e1", "one", "two")
    tool = ToolMessage(id="t1", role="tool", content="ok", tool_call_id="c1")

    restamped = transcript.with_streamed_ids([tool, _user("d1", "one"), _user("d2", "two")])

    assert restamped[0] == tool
    assert isinstance(restamped[1], ActivityMessage)
    assert (restamped[1].id, len(restamped)) == ("e1", 2)


def test_deliveries_are_matched_in_stream_order_past_one_another() -> None:
    transcript = RunTranscript()
    _delivered(transcript, "e1", "same")
    _delivered(transcript, "e2", "same")

    restamped = transcript.with_streamed_ids([_user("d1", "same"), _user("d2", "same")])

    assert [message.id for message in restamped] == ["e1", "e2"]


def test_an_activity_of_another_type_does_not_stop_a_delivery_being_matched() -> None:
    transcript = RunTranscript()
    transcript.add(ActivitySnapshotEvent(message_id="s1", activity_type="a2ui-surface", content={}))
    _delivered(transcript, "e1", "note")

    restamped = transcript.with_streamed_ids([_user("d1", "note")])

    assert [message.id for message in restamped] == ["e1"]


def test_one_unmatched_delivery_leaves_every_delivery_as_dumped() -> None:
    transcript = RunTranscript()
    _delivered(transcript, "e1", "kept")
    _delivered(transcript, "e2", "not in the dump")
    dumped = [_user("d1", "kept"), _user("d2", "other words")]

    assert transcript.with_streamed_ids(dumped) == dumped


def test_a_delivery_with_no_messages_takes_nothing() -> None:
    transcript = RunTranscript()
    _delivered(transcript, "e1")
    dumped = [_user("d1", "the user's own words")]

    assert transcript.with_streamed_ids(dumped) == dumped


def test_deliveries_the_dump_holds_out_of_stream_order_are_left_as_dumped() -> None:
    transcript = RunTranscript()
    _delivered(transcript, "e1", "first")
    _delivered(transcript, "e2", "second")
    dumped = [_user("d1", "second"), _user("d2", "first")]

    assert transcript.with_streamed_ids(dumped) == dumped
