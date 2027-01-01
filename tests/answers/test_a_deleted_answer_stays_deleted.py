from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.types.conversation import Conversation

from django_ag_ui.answers.answer_conversations import AnswerConversations
from django_ag_ui.answers.types.answer_run import AnswerRun
from tests.answers.test_answers_server import (
    _answered,
    _assistant_texts,
    _drain_rest,
    _get,
    _Model,
    _post,
    _server,
    _started,
)
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.plain_store import PlainStore

pytestmark = pytest.mark.django_db(transaction=True)

_ANSWER = {"id": "m1", "role": "assistant", "content": "the answer"}


async def _deleted_while_written(**options: Any) -> tuple[Any, _Model]:
    """A mount whose stored answer was deleted while it was written again."""
    model = _Model()
    server = _server(model, **options)
    first = await _answered(server)
    model.release.clear()
    stream = await _started(await _post(server, regenerate=True))
    request = AuthedAsyncRequestFactory().delete("/")
    await DefaultConversationStore().delete(first["thread_id"], request=request)
    model.release.set()
    await _drain_rest(stream)
    return server, model


@pytest.mark.parametrize("detach", [False, True])
async def test_an_answer_deleted_while_it_is_written_again_stays_deleted(detach: bool) -> None:
    server, model = await _deleted_while_written(detach=detach)

    assert await StoredConversation.objects.acount() == 0
    assert (await _get(server)).status_code == 404
    again = await _answered(server)
    assert (again["text"], len(model.calls)) == ("answer 3", 3)
    assert await _assistant_texts(again["thread_id"]) == ["answer 3"]


async def test_an_answer_in_a_store_without_the_conditional_save_comes_back_as_before() -> None:
    await _deleted_while_written(conversation_store=PlainStore())

    assert await StoredConversation.objects.acount() == 1
    assert not hasattr(AnswerConversations(PlainStore()), "save_existing")


async def test_an_existing_answer_is_replaced_with_its_record() -> None:
    store = AnswerConversations(DefaultConversationStore())
    request = AuthedAsyncRequestFactory().get("/")
    AnswerRun("run-1", []).attach(request)
    assert not await store.save_existing(Conversation("t1", [_ANSWER]), request=request)
    await store.save(Conversation("t1", [_ANSWER]), request=request)

    request = AuthedAsyncRequestFactory().get("/")
    AnswerRun("run-2", ["look"]).attach(request)
    again = {**_ANSWER, "content": "a newer one"}
    assert await store.save_existing(Conversation("t1", [again]), request=request)

    record = await store.record("t1", request=request)
    assert record is not None
    assert (record.run_id, record.failed_tools, record.completed) == ("run-2", ("look",), True)
    loaded = await store.load("t1", request=request)
    assert loaded is not None and loaded.messages == [again]


@pytest.mark.parametrize("recorded", [True, False])
async def test_an_answer_is_unchanged_since_it_was_loaded_only_if_it_still_says_the_same(
    recorded: bool,
) -> None:
    store = AnswerConversations(DefaultConversationStore())
    plain = AuthedAsyncRequestFactory().get("/")
    answering = AuthedAsyncRequestFactory().get("/")
    AnswerRun("run-1", []).attach(answering)
    await store.save(Conversation("t1", [_ANSWER]), request=answering if recorded else plain)
    read = await store.load("t1", request=plain)

    added = Conversation("t1", [_ANSWER, {**_ANSWER, "id": "m2"}])
    assert await store.save_existing(added, request=plain, unchanged_since=read)
    assert not await store.save_existing(added, request=plain, unchanged_since=read)

    await store.delete("t1", request=plain)
    assert not await store.save_existing(added, request=plain, unchanged_since=read)
