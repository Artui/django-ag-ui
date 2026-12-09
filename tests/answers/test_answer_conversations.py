from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from django.test import RequestFactory
from django.utils import timezone
from django_spec_agents import IdentifierTooLongError
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.preflight_identifiers import preflight_identifiers
from django_spec_agents.persistence.types.conversation import Conversation

from django_ag_ui.answers.answer_conversations import AnswerConversations
from django_ag_ui.answers.types.answer_record import AnswerRecord
from django_ag_ui.answers.types.answer_run import AnswerRun
from django_ag_ui.answers.types.shared_answer_run import SharedAnswerRun
from tests.authed_request_factory import authenticated_user

_ANSWER = {"id": "m1", "role": "assistant", "content": "the answer"}


def _request() -> Any:
    request = RequestFactory().get("/")
    request.user = authenticated_user()
    return request


@pytest.mark.django_db(transaction=True)
async def test_a_save_outside_an_answer_run_is_stored_as_given() -> None:
    store, request = AnswerConversations(DefaultConversationStore()), _request()

    await store.save(Conversation("t1", [_ANSWER]), request=request)

    loaded = await store.load("t1", request=request)
    assert loaded is not None
    assert loaded.messages == [_ANSWER]
    assert await store.record("t1", request=request) is None
    assert await store.record("missing", request=request) is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("shared", [False, True])
async def test_an_answer_run_keeps_its_record_out_of_load(shared: bool) -> None:
    inner = DefaultConversationStore()
    store, request = AnswerConversations(inner), _request()
    run = AnswerRun("run-1", ["mine"])
    run.attach(request)
    if shared:
        SharedAnswerRun("explain", "event:42", "t1", "1", ["peek", "look", "peek"]).attach(request)
    before = timezone.now()

    await store.save(Conversation("t1", [_ANSWER]), request=request)

    loaded = await store.load("t1", request=request)
    raw = await inner.load("t1", request=request)
    record = await store.record("t1", request=request)
    assert loaded is not None and raw is not None and record is not None
    assert loaded.messages == [_ANSWER]
    assert len(raw.messages) == 2
    assert record.failed_tools == (("look", "peek") if shared else ("mine",))
    assert record.run_id == "run-1"
    assert record.generated_at is not None
    assert before <= datetime.fromisoformat(record.generated_at) <= timezone.now()


@pytest.mark.django_db(transaction=True)
async def test_a_record_stored_before_its_fields_reads_them_as_none() -> None:
    inner = DefaultConversationStore()
    store, request = AnswerConversations(inner), _request()
    old = {
        "id": "ag-ui-answers-shared-run",
        "role": "developer",
        "content": '{"failed_tools": ["a"]}',
    }
    await inner.save(Conversation("t1", [_ANSWER, old]), request=request)

    assert await store.record("t1", request=request) == AnswerRecord(("a",), None, None)


@pytest.mark.django_db(transaction=True)
async def test_the_rest_of_the_store_is_the_wrapped_one() -> None:
    store, request = AnswerConversations(DefaultConversationStore()), _request()
    await store.save(Conversation("t1", [_ANSWER]), request=request)

    await store.rename("t1", "Named", request=request)

    assert await store.exists("t1", request=request)
    assert [meta.title for meta in await store.list(request=request)] == ["Named"]
    await store.delete("t1", request=request)
    assert not await store.exists("t1", request=request)


def test_identifier_checks_reach_the_wrapped_store() -> None:
    with pytest.raises(IdentifierTooLongError):
        preflight_identifiers(AnswerConversations(DefaultConversationStore()), thread_id="t" * 999)
