from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from asgiref.sync import async_to_sync
from django.http import HttpRequest
from django_spec_agents.headless.types.firing_queue import FiringQueue
from django_spec_agents.headless.types.firing_state import FiringState
from django_spec_agents.persistence.types.conversation_store import ConversationStore

from django_ag_ui.agent.refuse_stored import refuse_stored


class UnstoredQueue:
    """A mount's queue for its forks: enqueued under the claim, so a stored thread is refused."""

    def __init__(
        self,
        queue: FiringQueue,
        conversations: ConversationStore,
        request_for: Callable[[Any], HttpRequest],
    ) -> None:
        self._queue = queue
        self._conversations = conversations
        self._request_for = request_for

    def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
        request = self._request_for(actor)
        async_to_sync(refuse_stored)(self._conversations, params["thread_id"], request=request)
        return self._queue.enqueue(spec_name, params, actor=actor)

    def state(self, run_id: str) -> FiringState | None:
        return self._queue.state(run_id)


__all__ = ["UnstoredQueue"]
