from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, UserPromptPart
from pydantic_ai.ui._utils import get_ui_message_id

from django_ag_ui.agent import agent_session
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import (
    _DOWN,
    _OTHER_PNG,
    _PNG,
    _captioned,
    _post,
    _prompt,
    _row,
    _run,
    _ThreadStore,
    _user_named,
    _users,
    _view,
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
        assert "RUN_ERROR" in await _run(view, "r2", first, last, source="r1")
    await _run(view, "r3", new, source="r2")
    await _run(view, "r4", _prompt("u5", "branch"), source="r1")
    await _run(view, "r5", six := _prompt("u6", "six"), source="r3")

    row = _users(store)
    assert [row[0], *row[2:]] == [one, last, new, six]
    assert (row[1]["content"], "metadata" in row[1]) == ([{"type": "text", "text": "first"}], False)
