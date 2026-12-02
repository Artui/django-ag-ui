from __future__ import annotations

import dataclasses
import json
from typing import Any

from django.http import HttpRequest
from django_spec_agents.persistence.preflight_identifiers import preflight_identifiers
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import ConversationMetaList
from django_spec_agents.persistence.types.conversation_store import ConversationStore

from django_ag_ui.answers.types.shared_answer_run import SharedAnswerRun

RECORD_ID = "ag-ui-answers-shared-run"


class AnswerConversations:
    """The mount's conversation store; a shared answer is saved with its failed-tool record.

    The record is the row's last message, so it goes with the answer; ``load`` hides it."""

    def __init__(self, store: ConversationStore) -> None:
        self._store = store

    async def load(self, thread_id: str, *, request: HttpRequest) -> Conversation | None:
        conversation = await self._store.load(thread_id, request=request)
        if conversation is None or _record(conversation) is None:
            return conversation
        return dataclasses.replace(conversation, messages=conversation.messages[:-1])

    async def failed_tools(self, thread_id: str, *, request: HttpRequest) -> tuple[str, ...]:
        """The stored shared answer's failed tool names, ``()`` when it has none."""
        conversation = await self._store.load(thread_id, request=request)
        record = None if conversation is None else _record(conversation)
        return () if record is None else tuple(json.loads(record["content"])["failed_tools"])

    async def save(self, conversation: Conversation, *, request: HttpRequest) -> None:
        run = SharedAnswerRun.of(request)
        if run is not None:
            record = {"failed_tools": sorted(set(run.failed))}
            message = {"id": RECORD_ID, "role": "developer", "content": json.dumps(record)}
            conversation = dataclasses.replace(
                conversation, messages=[*conversation.messages, message]
            )
        await self._store.save(conversation, request=request)

    async def delete(self, thread_id: str, *, request: HttpRequest) -> None:
        await self._store.delete(thread_id, request=request)

    async def list(self, *, request: HttpRequest, limit: int | None = None) -> ConversationMetaList:
        return await self._store.list(request=request, limit=limit)

    async def exists(self, thread_id: str, *, request: HttpRequest) -> bool:
        return await self._store.exists(thread_id, request=request)

    def check_identifiers(self, **ids: str | None) -> None:
        preflight_identifiers(self._store, **ids)

    async def rename(self, thread_id: str, title: str, *, request: HttpRequest) -> None:
        await self._store.rename(thread_id, title, request=request)


def _record(conversation: Conversation) -> dict[str, Any] | None:
    last = conversation.messages[-1] if conversation.messages else None
    return last if isinstance(last, dict) and last.get("id") == RECORD_ID else None


__all__ = ["AnswerConversations"]
