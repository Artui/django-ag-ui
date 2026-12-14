from __future__ import annotations

from typing import Any

from django.http import HttpRequest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.types.conversation import Conversation

from tests.authed_request_factory import authenticated_user


async def _opened(thread_id: str) -> tuple[DefaultConversationStore, HttpRequest, Conversation]:
    """The thread through its store, as the owner its row names."""
    row = await StoredConversation.objects.aget(thread_id=thread_id)
    store, request = DefaultConversationStore(scope=row.scope), HttpRequest()
    request.user = authenticated_user(pk=row.owner_id)
    conversation = await store.load(thread_id, request=request)
    assert conversation is not None
    return store, request, conversation


async def load_messages(thread_id: str) -> list[dict[str, Any]]:
    """The stored transcript of ``thread_id``."""
    return (await _opened(thread_id))[2].messages


async def save_messages(thread_id: str, messages: list[dict[str, Any]]) -> None:
    """Replace the stored transcript of ``thread_id``, as its owner's save would."""
    store, request, _ = await _opened(thread_id)
    await store.save(Conversation(thread_id=thread_id, messages=messages), request=request)


__all__ = ["load_messages", "save_messages"]
