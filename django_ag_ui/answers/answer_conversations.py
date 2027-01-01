from __future__ import annotations

import dataclasses
import json
from typing import Any, cast

from django.http import HttpRequest
from django.utils import timezone
from django_spec_agents.persistence.preflight_identifiers import preflight_identifiers
from django_spec_agents.persistence.types.conditional_conversation_store import (
    ConditionalConversationStore,
)
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_meta import ConversationMetaList
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.utils import offer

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
        if callable(getattr(store, "save_existing", None)):
            offer(self, save_existing=self._save_existing)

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
            tuple(content["failed_tools"]),
            content.get("generated_at"),
            content.get("run_id"),
            completed=content.get("completed") is True,
        )

    async def wrote(self, thread_id: str, run_id: str, *, request: HttpRequest) -> bool:
        """Whether the stored answer is the one ``run_id`` wrote."""
        conversation = await self._store.load(thread_id, request=request)
        record = None if conversation is None else _record(conversation)
        return record is not None and _run_id(record) == run_id

    async def save(self, conversation: Conversation, *, request: HttpRequest) -> None:
        await self._store.save(_with_record(conversation, request), request=request)

    async def _save_existing(
        self,
        conversation: Conversation,
        *,
        request: HttpRequest,
        unchanged_since: Conversation | None = None,
    ) -> bool:
        if unchanged_since is not None:
            # As ``load`` gave it, so without the record that the stored answer ends on.
            stored = await self._store.load(conversation.thread_id, request=request)
            record = None if stored is None else _record(stored)
            if record is not None:
                read = [*unchanged_since.messages, record]
                unchanged_since = dataclasses.replace(unchanged_since, messages=read)
        return await cast("ConditionalConversationStore", self._store).save_existing(
            _with_record(conversation, request), request=request, unchanged_since=unchanged_since
        )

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


def _with_record(conversation: Conversation, request: HttpRequest) -> Conversation:
    """``conversation`` ending on the record of the answer run that saves it, if one does."""
    run, shared = AnswerRun.of(request), SharedAnswerRun.of(request)
    if run is None:
        return conversation
    failed = run.failed if shared is None else shared.failed
    record = {
        "failed_tools": sorted(set(failed)),
        "generated_at": timezone.now().isoformat(),
        "run_id": run.run_id,
        "completed": True,
    }
    message = {
        "id": RECORD_ID,
        "role": "developer",
        "content": "",
        "metadata": {RECORD_KEY: record},
    }
    return dataclasses.replace(conversation, messages=[*conversation.messages, message])


def _content(message: dict[str, Any]) -> dict[str, Any]:
    metadata = message.get("metadata") or {}
    return metadata.get(RECORD_KEY) or json.loads(message["content"])


def _run_id(message: dict[str, Any]) -> str | None:
    return _content(message).get("run_id")


def _record(conversation: Conversation) -> dict[str, Any] | None:
    last = conversation.messages[-1] if conversation.messages else None
    return last if isinstance(last, dict) and last.get("id") == RECORD_ID else None


__all__ = ["AnswerConversations"]
