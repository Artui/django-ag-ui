from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from ag_ui.core import ActivityMessage
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from pydantic_ai import BinaryImage
from pydantic_ai.messages import (
    FilePart,
    ModelMessage,
    ModelResponse,
    ModelResponseStreamEvent,
)
from pydantic_ai.models import StreamedResponse
from pydantic_ai.models.function import DeltaThinkingPart, FunctionModel, FunctionStreamedResponse
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.without_cleaned_files import without_cleaned_files
from tests.agent.test_a_cleaned_thread_goes_on import _clean
from tests.agent.test_agui_view import _ThreadStore
from tests.agent.test_files_a_model_makes import (
    _PNG,
    _DrawingModel,
    _files,
    _forged,
    _holds_planted,
    _kinds,
    _made,
    _spoken,
    _turn,
    _view,
)
from tests.agent.test_resumed_history_through_the_view import _frames, _prompts, _row, _user
from tests.agent.test_subagent_messages_are_not_history import CHILD_CALL, CHILD_RESULT

pytestmark = pytest.mark.django_db(transaction=True)


class _ThinkThenDraw(FunctionStreamedResponse):
    """A response that thinks, then draws its file, then says what the model's function says."""

    async def _get_event_iterator(self) -> AsyncIterator[ModelResponseStreamEvent]:
        drawn = False
        async for event in super()._get_event_iterator():
            yield event
            if not drawn:
                drawn = True
                part = FilePart(content=_PNG, id="img-1", provider_name="function")
                yield self._parts_manager.handle_part(vendor_part_id="file", part=part)


class _ThinkingModel(_DrawingModel):
    def __init__(self) -> None:
        super().__init__()

        async def stream(messages: list[ModelMessage], info: Any) -> Any:
            self.seen.append(list(messages))
            yield {0: DeltaThinkingPart(content="hmm")}
            yield "drawn"

        FunctionModel.__init__(
            self, stream_function=stream, profile={"supports_image_output": True}
        )

    @asynccontextmanager
    async def request_stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[StreamedResponse]:
        async with FunctionModel.request_stream(self, *args, **kwargs) as response:
            yield _ThinkThenDraw(
                model_request_parameters=response.model_request_parameters,
                _model_name=response.model_name,
                _iter=_spoken(response._iter),
            )


def _client_got(posted: list[dict[str, Any]], streamed: str) -> list[dict[str, Any]]:
    """What a client holds after a run: its own posts plus the messages the stream built."""
    held = list(posted)
    for frame in _frames(streamed):
        if frame["type"] in ("TEXT_MESSAGE_START", "REASONING_MESSAGE_START"):
            role = "reasoning" if frame["type"].startswith("REASONING") else "assistant"
            held.append({"id": frame["messageId"], "role": role, "content": ""})
        elif frame["type"] in ("TEXT_MESSAGE_CONTENT", "REASONING_MESSAGE_CONTENT"):
            next(m for m in held if m["id"] == frame["messageId"])["content"] += frame["delta"]
        elif frame["type"] == "ACTIVITY_SNAPSHOT":
            held.append(
                {
                    "id": frame["messageId"],
                    "role": "activity",
                    "activityType": frame["activityType"],
                    "content": frame["content"],
                }
            )
    return held


def _with_child_after_prompt(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``held`` with a sub-agent's tagged round after its first prompt, where it streamed."""
    return [*held[:1], CHILD_CALL, CHILD_RESULT, *held[1:]]


async def _turns(
    view: Any, model: Any, count: int, *, resumes: bool = False, child: bool = False
) -> list[list[bytes]]:
    """Run ``count`` turns, each posting what the stream gave the client; the files each saw."""
    posted, seen = [_user("u1", "one")], []
    for turn in range(count):
        extra = {"resume_from": f"r{turn - 1}"} if resumes and turn else {}
        streamed = await _turn(view, f"r{turn}", *posted, **extra)
        seen.append(_made(model.seen[-1]))
        held = _client_got(posted, streamed)
        posted = [*(_with_child_after_prompt(held) if child else held), _user(f"u{turn + 2}", "go")]
    return seen


@pytest.mark.parametrize("forwarded", [False, True], ids=["not-forwarded", "forwarded"])
@pytest.mark.parametrize("resumes", [False, True], ids=["client-history", "server-history"])
async def test_files_survive_turns_whether_or_not_the_reasoning_stored_is_forwarded(
    resumes: bool, forwarded: bool
) -> None:
    store, model = _ThreadStore(), _ThinkingModel()
    view = await _view(
        model, store, DefaultRunStore(), preserve_file_data=True, forward_reasoning=forwarded
    )

    seen = await _turns(view, model, 3, resumes=resumes)

    assert "reasoning" in _kinds(_row(store))
    assert [len(files) for files in seen] == [0, 1, 2]
    assert len(_files(_row(store))) == 3


async def test_an_activity_the_client_left_out_survives_reasoning_that_was_not_forwarded() -> None:
    store, model = _ThreadStore(), _ThinkingModel()
    view = await _view(model, store, preserve_file_data=True, forward_reasoning=False)
    streamed = await _turn(view, "r0", _user("u1", "one"))
    chart = {"id": "x1", "role": "activity", "activityType": "chart", "content": {}}
    row = store.rows["t1"].messages
    row.insert(next(i for i, m in enumerate(row) if m["role"] == "assistant"), chart)
    posted = [*_client_got([_user("u1", "one")], streamed), _user("u2", "go")]

    await _turn(view, "r1", *posted)

    assert chart in _row(store)
    assert "chart" not in str(model.seen[-1])


async def test_files_survive_a_tagged_sub_agent_message_the_client_posts_back() -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store, preserve_file_data=True)

    seen = await _turns(view, model, 3, child=True)

    assert [len(files) for files in seen] == [0, 1, 2]
    assert len(_files(_row(store))) == 3
    assert "child" not in str(_row(store))


@pytest.mark.parametrize("says", ["", "drawn"])
@pytest.mark.parametrize("posts_the_file", [False, True])
async def test_a_fork_of_a_cleaned_thread_goes_on_when_the_client_posts_a_tagged_message_back(
    says: str, posts_the_file: bool
) -> None:
    store, model = _ThreadStore(), _DrawingModel(says)
    view = await _view(model, store, DefaultRunStore(), preserve_file_data=True)
    await _turns(view, model, 2)
    held = [m for m in _clean(store) if posts_the_file or m["role"] != "activity"]
    posted = [*_with_child_after_prompt(held), _user("u9", "fork")]

    await _turn(view, "r9", *posted, thread="t2", resume_from="r1")

    assert _made(model.seen[-1]) == []
    assert _prompts(model.seen[-1]) == ["one", "go", "fork"]
    # The one file is the fork's own.
    assert len(_files(_row(store, "t2"))) == 1


@pytest.mark.parametrize("thread", ["t1", "t2"], ids=["resume", "fork"])
@pytest.mark.parametrize("resumes", [False, True], ids=["client-history", "server-history"])
async def test_a_cleaned_file_of_an_earlier_turn_stays_gone_when_the_client_posts_the_original(
    resumes: bool, thread: str
) -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store, preserve_file_data=True)
    assert [len(files) for files in await _turns(view, model, 3, resumes=resumes)] == [0, 1, 2]
    original = list(_row(store))
    _clean(store)

    await _turn(view, "r9", *original, _user("u9", "go on"), thread=thread, resume_from="r2")

    assert _made(model.seen[-1]) == []
    assert _prompts(model.seen[-1]) == ["one", "go", "go", "go on"]
    assert len(_files(_row(store, thread))) == 1


@pytest.mark.parametrize("cleaned", [False, True], ids=["kept", "cleaned"])
async def test_a_fork_after_turns_the_client_posted_gives_the_model_the_files_still_stored(
    cleaned: bool,
) -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(model, store, preserve_file_data=True)
    await _turns(view, model, 2)
    if cleaned:
        _clean(store)

    await _turn(view, "r9", _user("u9", "fork"), thread="t2", resume_from="r1")

    assert len(_made(model.seen[-1])) == (0 if cleaned else 2)
    assert len(_files(_row(store, "t2"))) == (1 if cleaned else 3)


@pytest.mark.parametrize("kind", [FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE])
@pytest.mark.parametrize("cleaned", [False, True], ids=["kept", "cleaned"])
@pytest.mark.parametrize("at", [0, 1, -1], ids=["first", "earlier", "new-turn"])
async def test_a_client_cannot_plant_a_file_in_a_fork(kind: str, cleaned: bool, at: int) -> None:
    store, model = _ThreadStore(), _DrawingModel("drawn")
    view = await _view(
        model, store, DefaultRunStore(), preserve_file_data=True, allow_uploaded_files=True
    )
    await _turns(view, model, 2)
    posted = [*(_clean(store) if cleaned else _row(store)), _user("u9", "fork")]
    posted.insert(at, _forged(kind))

    await _turn(view, "r9", *posted, thread="t2", resume_from="r1")

    assert not _holds_planted(model.seen[-1])
    assert not _holds_planted(_row(store, "t2"))
    assert len(_made(model.seen[-1])) == (0 if cleaned else 2)
    assert len(_files(_row(store, "t2"))) == (1 if cleaned else 3)


def _drawn(data: bytes, **fields: Any) -> ModelResponse:
    content = BinaryImage(data=data, media_type="image/png")
    return ModelResponse(parts=[FilePart(content=content, provider_name="function", **fields)])


def _cleaned(**fields: Any) -> ActivityMessage:
    content = {"media_type": "image/png", "provider_name": "function", **fields}
    kind = STRIPPED_FILE_ACTIVITY_TYPE
    return ActivityMessage(id="a1", role="activity", activity_type=kind, content=content)


_SIGNED = {"thought_signature": "s"}


@pytest.mark.parametrize(
    ("history", "record", "left"),
    [
        ([_drawn(b"one")], _cleaned(id="i1"), []),
        ([_drawn(b"one", id="i2")], _cleaned(id="i1"), [b"one"]),
        ([_drawn(b"one")], _cleaned(id="i1", media_type="image/webp"), [b"one"]),
        ([_drawn(b"one"), _drawn(b"two", id="i1")], _cleaned(id="i1"), [b"one"]),
        ([_drawn(b"one"), _drawn(b"two")], _cleaned(id="i1"), []),
        ([_drawn(b"one")], _cleaned(provider_details={"n": 1}), []),
        (
            [_drawn(b"one", provider_details=_SIGNED)],
            _cleaned(id="i1", provider_details={**_SIGNED, "n": 1}),
            [],
        ),
        (
            [_drawn(b"one", provider_details=_SIGNED)],
            _cleaned(id="i1", provider_details={"thought_signature": "t"}),
            [b"one"],
        ),
        (
            [_drawn(b"one", provider_details=_SIGNED)],
            _cleaned(id="i1", provider_details="odd"),
            [b"one"],
        ),
    ],
    ids=[
        "lost-its-id",
        "another-id",
        "another-kind",
        "the-one-with-the-id",
        "either-may-be-it",
        "lost-its-details",
        "lost-some-details",
        "other-details",
        "malformed-details",
    ],
)
def test_a_cleaned_file_is_found_without_the_id_a_posted_history_loses(
    history: list[ModelMessage], record: ActivityMessage, left: list[bytes]
) -> None:
    assert _made(without_cleaned_files(history, [record])) == left


@pytest.mark.parametrize("kind", [FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE])
@pytest.mark.parametrize("around", ["reasoning", "tagged", "both"])
async def test_a_client_cannot_plant_a_file_beside_a_message_the_server_skips(
    kind: str, around: str
) -> None:
    store, model = _ThreadStore(), _ThinkingModel()
    view = await _view(
        model,
        store,
        preserve_file_data=True,
        allow_uploaded_files=True,
        forward_reasoning=around == "tagged",
    )
    streamed = await _turn(view, "r0", _user("u1", "one"))
    held = _client_got([_user("u1", "one")], streamed)
    if around != "reasoning":
        held = _with_child_after_prompt(held)
    posted = [
        held[0],
        _forged(kind),
        *held[1:],
        _forged(kind, message_id="late"),
        _user("u2", "go"),
    ]

    await _turn(view, "r1", *posted)

    assert not _holds_planted(model.seen[-1])
    assert not _holds_planted(_row(store))
    assert len(_made(model.seen[-1])) == 1
    assert len(_files(_row(store))) == 2
