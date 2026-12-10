from __future__ import annotations

import dataclasses
import json
from typing import Any

from django.http import HttpRequest
from django.utils import timezone
from django_spec_agents.persistence.preflight_identifiers import preflight_identifiers
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import ConversationMetaList
from django_spec_agents.persistence.types.conversation_store import ConversationStore

from django_ag_ui.answers.types.answer_record import AnswerRecord
from django_ag_ui.answers.types.answer_run import AnswerRun
from django_ag_ui.answers.types.shared_answer_run import SharedAnswerRun

RECORD_ID = "ag-ui-answers-shared-run"
RECORD_KEY = "answer_record"


class AnswerConversations:
    """The mount's conversation store; an answer run is saved with its ``AnswerRecord``.

    The record is the row's last message, so it goes with the answer; ``load`` hides it."""

    def __init__(self, store: ConversationStore) -> None:
        self._store = store

    async def load(self, thread_id: str, *, request: HttpRequest) -> Conversation | None:
        conversation = await self._store.load(thread_id, request=request)
        if conversation is None or _record(conversation) is None:
            return conversation
        return dataclasses.replace(conversation, messages=conversation.messages[:-1])

    async def record(self, thread_id: str, *, request: HttpRequest) -> AnswerRecord | None:
        """The stored answer's record, ``None`` for an answer stored without one."""
        conversation = await self._store.load(thread_id, request=request)
        message = None if conversation is None else _record(conversation)
        if message is None:
            return None
        content = _content(message)
        return AnswerRecord(
            tuple(content["failed_tools"]), content.get("generated_at"), content.get("run_id")
        )

    async def load_run(
        self, thread_id: str, run_id: str, *, request: HttpRequest
    ) -> Conversation | None:
        """The stored answer when ``run_id`` wrote it, else ``None``."""
        conversation = await self._store.load(thread_id, request=request)
        record = None if conversation is None else _record(conversation)
        if record is None or _run_id(record) != run_id:
            return None
        assert conversation is not None
        return dataclasses.replace(conversation, messages=conversation.messages[:-1])

    async def save(self, conversation: Conversation, *, request: HttpRequest) -> None:
        run, shared = AnswerRun.of(request), SharedAnswerRun.of(request)
        if run is not None:
            failed = run.failed if shared is None else shared.failed
            record = {
                "failed_tools": sorted(set(failed)),
                "generated_at": timezone.now().isoformat(),
                "run_id": run.run_id,
            }
            message = {
                "id": RECORD_ID,
                "role": "developer",
                "content": "",
                "metadata": {RECORD_KEY: record},
            }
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


def _content(message: dict[str, Any]) -> dict[str, Any]:
    metadata = message.get("metadata") or {}
    return metadata.get(RECORD_KEY) or json.loads(message["content"])


def _run_id(message: dict[str, Any]) -> str | None:
    return _content(message).get("run_id")


def _record(conversation: Conversation) -> dict[str, Any] | None:
    last = conversation.messages[-1] if conversation.messages else None
    return last if isinstance(last, dict) and last.get("id") == RECORD_ID else None


__all__ = ["AnswerConversations"]
