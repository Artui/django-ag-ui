from __future__ import annotations

from django.http import HttpRequest
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.types.conversation_store import ConversationStore

from django_ag_ui.agent.thread_stored_error import ThreadStoredError


async def refuse_stored(store: ConversationStore, thread_id: str, *, request: HttpRequest) -> None:
    """Raise ``ThreadStoredError`` for a thread the caller has stored; anonymous may have none."""
    try:
        stored = await store.exists(thread_id, request=request)
    except AnonymousOperationError:
        return
    if stored:
        raise ThreadStoredError(thread_id)


__all__ = ["refuse_stored"]
