from __future__ import annotations

from django.http import HttpRequest
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore

from django_ag_ui.persistence.saved_owner import saved_owner


async def stored_for_caller(
    store: ConversationStore, loaded: Conversation | None, request: HttpRequest
) -> bool:
    """Whether ``loaded`` is the caller's to save: a ``load`` may open another person's thread."""
    if loaded is None or not callable(getattr(store, "save_existing", None)):
        return False
    if loaded.owner_id == saved_owner(request):
        return True
    try:
        return await store.exists(loaded.thread_id, request=request)
    except AnonymousOperationError:
        return False


__all__ = ["stored_for_caller"]
