from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

import pytest
from ag_ui.core import Message
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic import TypeAdapter
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ToolReturnPart,
    UploadedFile,
    UserPromptPart,
)
from pydantic_ai.ui._utils import get_ui_message_id, set_ui_message_id

from django_ag_ui.agent import agent_session
from django_ag_ui.agent.agent_session import _ClientFilesAdapter
from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.prompts_apart import prompts_apart
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import (
    _DOWN,
    _OTHER_PNG,
    _PNG,
    _captioned,
    _KilledStore,
    _post,
    _prompt,
    _row,
    _run,
    _ThreadStore,
    _user_named,
    _users,
    _view,
)
from tests.agent.test_kept_user_messages_are_stored_once import (
    _BOTH,
    _after_an_unsaved_prompt,
    _prompt_ids,
)


async def _snapshot(user: Any, run_id: str) -> list[ModelMessage]:
    request = _post(b"{}")
    request.user = user
    snapshot = await DefaultStepStore(request).latest_snapshot(run_id=run_id)
    assert snapshot is not None
    return snapshot.messages


@pytest.mark.django_db(transaction=True)
async def test_the_record_holds_no_text_and_no_bytes_and_never_reaches_the_client() -> None:
    store, user = _ThreadStore(), await _user_named("reader")
    view = _view(user, store, *"abcd")
    body = await _run(view, "r1", _prompt("u1", _captioned("a secret")), _prompt("u2", "two"))
    body += await _run(view, "r2", _prompt("u3", "three"), source="r1")

    records = [(m.metadata or {}).get(ClientPrompt.KEY) for m in await _snapshot(user, "r2")]
    assert [record and [one["id"] for one in record] for record in records] == [
        ["u1", "u2"],
        None,
        ["u3"],
        None,
    ]
    assert "a secret" not in json.dumps(records) and _PNG not in json.dumps(records)
    assert ClientPrompt.KEY not in body + json.dumps(_row(store))


def _as_before_the_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs mark a request as they did before 0.130.0: by its one id, and not after a merge."""

    def marked(loaded: Any, posted: Any, load: Any) -> Any:
        sent = {message.id: message.metadata for message in posted}
        for message in loaded:
            if (held := sent.get(get_ui_message_id(message) or "")) is not None:
                message.metadata = {**message.metadata, CLIENT_METADATA_KEY: held}
            parts = [part for part in message.parts if isinstance(part, UserPromptPart)]
            if files := [name for part in parts for name in ClientPrompt.of(part).files]:
                message.metadata = {**message.metadata, CLIENT_FILES_KEY: files}
        return loaded

    monkeypatch.setattr(agent_session, "with_client_prompts", marked)
    monkeypatch.setattr(agent_session, "MarkClientPrompts", AbstractCapability)


@pytest.mark.django_db(transaction=True)
async def test_a_run_from_before_the_record_gives_back_what_it_did(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("old"), store, *"abcd")
    one, first = _prompt("u1", "one"), _prompt("u2", _captioned("first"))
    last = _prompt("u3", _captioned("last", _OTHER_PNG))
    with monkeypatch.context() as before:
        _as_before_the_record(before)
        await _run(view, "r1", one)
        await _run(view, "r2", first, last, source="r1")
    await _run(view, "r3", _prompt("u4", "branch"), source="r1")
    await _run(view, "r4", five := _prompt("u5", "five"), source="r2")

    row = _users(store)
    assert [row[0], *row[2:]] == [one, last, five]
    assert (row[1]["content"], "metadata" in row[1]) == ([{"type": "text", "text": "first"}], False)


@pytest.mark.django_db(transaction=True)
async def test_a_prompt_from_before_the_record_keeps_what_it_had_once_joined_to_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("upgraded"), store, "a", _DOWN, *"bcd")
    one, first = _prompt("u1", "one"), _prompt("u2", _captioned("first"))
    last, new = _prompt("u3", _captioned("last", _OTHER_PNG)), _prompt("u4", _captioned("new"))
    with monkeypatch.context() as before:
        _as_before_the_record(before)
        await _run(view, "r1", one)
        sent = _prompt("u0", "before it"), first, last
        assert "RUN_ERROR" in await _run(view, "r2", *sent, source="r1")
    await _run(view, "r3", new, source="r2")
    await _run(view, "r4", _prompt("u5", "branch"), source="r1")
    await _run(view, "r5", six := _prompt("u6", "six"), source="r3")

    row = _users(store)
    assert [row[0], *row[3:]] == [one, last, new, six]
    assert [message["content"] for message in row[1:3]] == [
        "before it",
        [{"type": "text", "text": "first"}],
    ]
    assert not any("metadata" in message for message in row[1:3])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("failures", [0, 1], ids=["answered", "after-a-failed-prompt"])
async def test_prompts_a_killed_run_had_before_the_record_come_back_by_what_its_log_holds(
    monkeypatch: pytest.MonkeyPatch, failures: int
) -> None:
    store = _KilledStore()
    steps = ["a", *[_DOWN] * failures, *"bc"]
    view = _view(await _user_named("killed"), store, *steps, run_store=DefaultRunStore())
    one, first, last = _prompt("u1", "one"), _prompt("u2", "first"), _prompt("u3", "last")
    failed = [_prompt("u0", "failed")][:failures]
    with monkeypatch.context() as before:
        _as_before_the_record(before)
        await _run(view, "r1", one)
        for prompt in failed:
            assert "RUN_ERROR" in await _run(view, "r0", prompt, source="r1")
        store.killed = True
        await _run(view, "r2", first, last, source="r0" if failed else "r1")
    store.killed = False
    await _run(view, "r3", four := _prompt("u4", "four"), source="r2")

    said = [(prompt["id"], prompt["content"]) for prompt in _users(store)]
    assert said == [(sent["id"], sent["content"]) for sent in (one, *failed, first, last, four)]


@pytest.mark.django_db(transaction=True)
async def test_a_killed_prompt_from_before_the_record_is_not_taken_for_one_that_reads_the_same(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _as_before_the_record(monkeypatch)

    thread = await _after_an_unsaved_prompt("go on", "go on")

    assert _prompt_ids(thread) == _BOTH


def _records(loaded: list[ModelMessage]) -> list[Any]:
    """The id and the number of inline files of each prompt recorded on each message."""
    records = [(message.metadata or {}).get(ClientPrompt.KEY) for message in loaded]
    return [record and [(one["id"], len(one["files"])) for one in record] for record in records]


def test_each_prompt_is_recorded_under_the_message_that_posted_it() -> None:
    file = UploadedFile(file_id="file-1", provider_name="openai", media_type="application/pdf")
    (uploaded,) = _ClientFilesAdapter.dump_messages(
        [ModelRequest([UserPromptPart([file])])], preserve_file_data=True
    )
    unknown = {"type": "file", "value": "file-2", "provider": "nobody", "mimeType": "image/png"}
    posted = [
        _prompt("nothing", []),
        uploaded.model_dump(by_alias=True),
        _prompt("u1", _captioned("one")),
        _prompt("refused", [{"type": "image", "source": unknown}]),
        _prompt("u2", "two"),
        {"id": "a1", "role": "assistant", "content": "answer"},
        _prompt("u3", _captioned("three")),
    ]
    sent = TypeAdapter(list[Message]).validate_python(posted)

    loaded = _ClientFilesAdapter.load_messages(sent, preserve_file_data=True)

    # The uploaded file is a prompt that no user message posted.
    assert _records(loaded) == [[("", 0), ("u1", 1), ("u2", 0)], None, [("u3", 1)]]
    assert loaded[2].metadata is not None
    assert loaded[2].metadata[ClientPrompt.KEY][0]["metadata"] == {"attachments": ["file-u3"]}


def _recorded(name: str, *parts: Any) -> ModelRequest:
    """A request named ``name`` that records its user prompts as ``p1``, ``p2`` and so on."""
    prompts = [part for part in parts if isinstance(part, UserPromptPart)]
    record = [asdict(ClientPrompt.of(part, f"p{at}")) for at, part in enumerate(prompts, 1)]
    request = ModelRequest(parts=list(parts), metadata={ClientPrompt.KEY: record})
    set_ui_message_id(request, name)
    return request


@pytest.mark.parametrize(("name", "rest"), [("p2", None), ("the-tool-message", "the-tool-message")])
def test_what_follows_the_last_prompt_of_a_request_keeps_only_an_id_of_its_own(
    name: str, rest: str | None
) -> None:
    result = ToolReturnPart("note", "noted", tool_call_id="c1")
    request = _recorded(name, UserPromptPart("one"), UserPromptPart("two"), result)

    apart = prompts_apart([request])

    assert [get_ui_message_id(message) for message in apart] == ["p1", "p2", rest]
    assert [len(message.parts) for message in apart] == [1, 1, 1]


def test_a_prompt_with_no_id_and_no_record_is_told_by_what_it_says() -> None:
    part = UserPromptPart("one")

    assert client_prompts_of(ModelRequest([part])) == [(part, ClientPrompt.of(part))]
