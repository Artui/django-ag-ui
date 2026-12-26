from __future__ import annotations

import base64
import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredSnapshot
from pydantic_ai.messages import BinaryContent, ModelMessage, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_a_note_of_a_killed_retry import _Retried
from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _copying
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import _body, _row, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_LOGGED = pytest.mark.parametrize("logged", [False, True], ids=["steps", "runs"])


def _image(name: str) -> dict[str, Any]:
    value = base64.b64encode(name.encode()).decode()
    source = {"type": "data", "value": value, "mimeType": "image/png"}
    return {"type": "image", "source": source}


def _linked(name: str) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "url", "value": f"https://example.com/{name}.png"}}


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _prompt(name: str, content: Any) -> dict[str, Any]:
    return {"id": name, "role": "user", "content": content}


def _shows(content: Any) -> list[Any]:
    """Each text of a posted ``content``, and each file by its bytes or its address."""
    if isinstance(content, str):
        return [content]
    sources = [part.get("source", {}) for part in content]
    return [
        part["text"]
        if part["type"] == "text"
        else base64.b64decode(source["value"])
        if source["type"] == "data"
        else source["value"]
        for part, source in zip(content, sources, strict=True)
    ]


class _Mount:
    """A mount for one signed-in user, whose model records what it was sent."""

    def __init__(self, user: Any, *, logged: bool, answer: str | None = None) -> None:
        self._answer = answer
        self.fails = False
        self.store = _ThreadStore()
        self.seen: list[list[ModelMessage]] = []
        self._view = DjangoAGUIView(
            _registry(),
            model=FunctionModel(stream_function=self._stream),
            step_store=DefaultStepStore,
            conversation_store=self.store,
            get_user=lambda _request: user,
            **({"run_store": DefaultRunStore()} if logged else {}),
        )

    async def _stream(self, messages: list[ModelMessage], _info: Any) -> Any:
        self.seen.append(list(messages))
        if self.fails:
            raise RuntimeError("provider down")
        yield self._answer or f"Answer {len(self.seen)}."

    async def run(self, name: str, *posted: dict[str, Any], source: str | None = None) -> None:
        resumed = {"resume_from": source} if source else {}
        answer = await self._view(_post(_body(list(posted), run_id=name)), **resumed)
        assert answer.status_code == 200
        await _drain(answer)

    @property
    def shown(self) -> dict[str, list[Any]]:
        """What each prompt of the stored thread shows, by id."""
        row = [message for message in _row(self.store) if message["role"] == "user"]
        return {message["id"]: _shows(message["content"]) for message in row}

    @property
    def read(self) -> list[Any]:
        """The first prompt as the model last read it: each text, and what names each file."""
        parts = [part for message in self.seen[-1] for part in message.parts]
        content = next(part.content for part in parts if isinstance(part, UserPromptPart))
        return [
            one.data if isinstance(one, BinaryContent) else getattr(one, "url", one)
            for one in ([content] if isinstance(content, str) else content)
        ]


_ONE = _text("one")
_CASES = {
    "bare": ([_image("a")], [_image("b")]),
    "captioned": ([_ONE, _image("a")], [_ONE, _image("b")]),
    "text-then-image": ("one", [_ONE, _image("b")]),
    "image-then-text": ([_ONE, _image("a")], "one"),
    "one-then-two": ([_image("a")], [_image("a"), _image("b")]),
    "links": ([_ONE, _linked("a")], [_ONE, _linked("b")]),
    "link-then-image": ([_linked("a")], [_image("b")]),
    "image-then-link": ([_image("a")], [_linked("b")]),
}


@_LOGGED
@pytest.mark.parametrize(("first", "again"), _CASES.values(), ids=_CASES)
async def test_a_branch_from_before_another_image_shows_the_one_its_model_read(
    first: Any, again: Any, logged: bool
) -> None:
    mount = _Mount(await _user_named("brancher"), logged=logged)
    await mount.run("r1", _prompt("u1", first))
    await mount.run("r2", _prompt("u1", again), source="r1")
    assert mount.read == _shows(again)
    assert mount.shown == {"u1": _shows(again)}

    await mount.run("r3", _prompt("u3", "three"), source="r1")

    assert mount.read == _shows(first)
    assert mount.shown == {"u1": _shows(first), "u3": ["three"]}

    await mount.run("r4", _prompt("u4", "four"), source="r2")

    assert mount.read == _shows(again)
    assert mount.shown == {"u1": _shows(again), "u4": ["four"]}


@_LOGGED
async def test_a_branch_whose_answer_reads_the_same_shows_the_image_its_model_read(
    logged: bool,
) -> None:
    mount = _Mount(await _user_named("brancher"), logged=logged, answer="A cat.")
    await mount.run("r1", _prompt("u1", [_ONE, _image("a")]))
    await mount.run("r2", _prompt("u1", [_ONE, _image("b")]), source="r1")

    await mount.run("r3", _prompt("u3", "three"), source="r1")

    assert mount.read == ["one", b"a"]
    assert mount.shown == {"u1": ["one", b"a"], "u3": ["three"]}


async def test_an_image_sent_again_beside_a_new_prompt_stays_when_that_one_is_asked_again() -> None:
    mount = _Mount(await _user_named("brancher"), logged=False)
    first, again = _prompt("u1", [_image("a")]), _prompt("u1", [_image("b")])
    await mount.run("r1", first)
    await mount.run("r2", again, source="r1")

    await mount.run("r3", again, _prompt("u3", "three"), source="r1")
    assert mount.shown == {"u1": [b"b"], "u3": ["three"]}

    await mount.run("r4", _prompt("u4", "four"), source="r3")
    assert mount.shown == {"u1": [b"b"], "u3": ["three"], "u4": ["four"]}

    # The model reads both images, and the thread shows the one sent last.
    await mount.run("r5", _prompt("u3", "three, again"), source="r3")
    asked = [part for message in mount.seen[-1] for part in message.parts]
    read = [part.content for part in asked if isinstance(part, UserPromptPart)]
    images = [part.data for content in read for part in content if isinstance(part, BinaryContent)]
    assert (images, read[-1]) == ([b"a", b"b"], "three, again")
    assert mount.shown == {"u1": [b"b"], "u3": ["three, again"]}


@_LOGGED
async def test_an_image_sent_after_a_run_that_failed_stays_in_the_thread(logged: bool) -> None:
    mount = _Mount(await _user_named("unlucky"), logged=logged)
    await mount.run("r1", _prompt("u1", "one"))
    mount.fails = True
    await mount.run("r2", _prompt("u2", [_text("two"), _image("a")]), source="r1")
    mount.fails = False
    await mount.run("r3", _prompt("u3", [_text("three"), _image("b")]), source="r2")

    await mount.run("r4", _prompt("u4", "four"), source="r3")

    assert mount.shown == {
        "u1": ["one"],
        "u2": ["two", b"a"],
        "u3": ["three", b"b"],
        "u4": ["four"],
    }


_DATA_ADDRESS = "data:image/png;base64," + base64.b64encode(b"a" * 3000).decode()
_SIGNED_ADDRESS = "https://example.com/a.png?signature=secret"


@pytest.mark.parametrize(
    ("address", "read", "times"),
    # pydantic-ai sends its model no ``data:`` address.
    [(_DATA_ADDRESS, ["one"], 0), (_SIGNED_ADDRESS, ["one", _SIGNED_ADDRESS], 1)],
    ids=["data-address", "signed-link"],
)
async def test_the_record_of_a_linked_file_does_not_hold_its_address(
    address: str, read: list[str], times: int
) -> None:
    mount = _Mount(await _user_named("brancher"), logged=False)
    linked = {"type": "image", "source": {"type": "url", "value": address}}

    await mount.run("r1", _prompt("u1", [_ONE, linked]))

    assert mount.read == read
    saved = [snapshot async for snapshot in StoredSnapshot.objects.filter(run_id="r1")]
    assert saved
    assert json.dumps(saved[-1].messages).count(address) == times


async def test_a_compaction_that_copied_the_first_image_leaves_the_one_sent_last() -> None:
    thread = _Retried(await _user_named("brancher"), _copying(3), alike=False)
    await thread.turn("r1", posted=[_prompt("u1", [_ONE, _image("a")])], notes=[])
    again = [_prompt("u1", [_ONE, _image("b")]), _prompt("u2", "two")]
    await thread.turn("r2", source="r1", posted=again, killed=True, notes=[["a note"]])

    await thread.turn("r3", source="r2", posted=[_prompt("u3", "three")], notes=[])

    first, second = thread.row[:2]
    assert _shows(first["content"]) == ["one", b"b"]
    assert second["content"] == "two"
