from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from django.utils import timezone
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredThreadRun

from tests.agent.is_start_save import is_start_save


class KilledWorker:
    """The three stores of a mount whose worker can die: what they are told after that is lost.

    Uses nothing of this package, so that an older release can be played with it."""

    def __init__(self) -> None:
        self.killed = False
        # Died with a request unanswered: no step is stored from then on.
        self.gone = False
        self.conversations = _Conversations(self)
        self.runs = _Runs(self)

    def steps(self, request: Any) -> DefaultStepStore:
        return _Steps(self, request)


class _Conversations(DefaultConversationStore):
    def __init__(self, worker: KilledWorker) -> None:
        super().__init__()
        self._worker = worker

    async def save(self, conversation: Any, **options: Any) -> Any:
        if self._worker.gone:
            return None
        if not self._worker.killed or is_start_save(conversation):
            return await super().save(conversation, **options)

    async def save_existing(self, conversation: Any, **options: Any) -> bool:
        if self._worker.gone or (self._worker.killed and not is_start_save(conversation)):
            return True
        return await self._save_existing_offered(conversation, **options)


class _Steps(DefaultStepStore):
    def __init__(self, worker: KilledWorker, request: Any) -> None:
        super().__init__(request)
        self._worker = worker

    async def save_snapshot(self, snapshot: Any) -> None:
        if not self._worker.gone:
            await super().save_snapshot(snapshot)


class _Runs(DefaultRunStore):
    def __init__(self, worker: KilledWorker) -> None:
        super().__init__()
        self._worker = worker

    async def append(self, run_id: str, events: Sequence[Any], *, request: Any) -> int | None:
        if self._worker.killed:
            ends = ("RUN_FINISHED", "RUN_ERROR")
            events = [event for event in events if event["type"] not in ends]
        return await super().append(run_id, events, request=request)

    async def finish(self, *args: Any, **options: Any) -> bool:
        if not self._worker.killed:
            return await super().finish(*args, **options)
        # A dead worker keeps its claim on the thread until the claim runs out.
        lapsed = timezone.now() - timedelta(seconds=1)
        await StoredThreadRun.objects.aupdate(lease_expires_at=lapsed)
        return True


__all__ = ["KilledWorker"]
