from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.persistence.types.conversation import Conversation

from tests.agent.test_a_run_that_met_the_round_limit import _Chat
from tests.agent.test_resumed_history_through_the_view import _user
from tests.authed_request_factory import AuthedAsyncRequestFactory

pytestmark = pytest.mark.django_db(transaction=True)


class _Redacting(DefaultConversationStore):
    """A project's store that overrides ``save`` alone, to keep a number out of the database."""

    async def save(self, conversation: Conversation, *, request: Any) -> None:
        kept = [
            {**m, "content": m["content"].replace("4711", "****")}
            if isinstance(m.get("content"), str)
            else m
            for m in conversation.messages
        ]
        await super().save(replace(conversation, messages=kept), request=request)


@pytest.mark.parametrize(
    "store",
    [
        pytest.param(_Redacting(), id="bare"),
        pytest.param(ScopedConversationStore(_Redacting(), scope="desk"), id="scoped"),
    ],
)
async def test_every_run_saves_through_the_save_a_project_wrote(store: Any) -> None:
    chat = _Chat(conversation_store=store)

    await chat.run("r1", [_user("u1", "my number is 4711")])
    await chat.run("r2", [_user("u2", "again, 4711")])

    request = AuthedAsyncRequestFactory().get("/")
    thread = await store.load("t1", request=request)
    texts = [m["content"] for m in thread.messages if m["role"] == "user"]
    assert texts == ["my number is ****", "again, ****"]
