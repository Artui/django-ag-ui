from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django_spec_agents.headless.types.firing_queue import FiringQueue
from django_spec_agents.headless.types.firing_state import FiringState

from django_ag_ui.agent.thread_stored_error import ThreadStoredError
from django_ag_ui.agent.unstored_queue import UnstoredQueue
from tests.agent.test_agui_view import _ThreadStore
from tests.authed_request_factory import AuthedRequestFactory, authenticated_user


class _Queue:
    def __init__(self) -> None:
        self.sent: list[tuple[str, Mapping[str, Any], Any]] = []

    def enqueue(self, spec_name: str, params: Mapping[str, Any], *, actor: Any) -> str:
        self.sent.append((spec_name, params, actor))
        return "f1"

    def state(self, run_id: str) -> FiringState | None:
        return FiringState.PENDING if run_id == "f1" else None


async def test_only_a_firing_on_a_thread_not_yet_stored_reaches_the_queue() -> None:
    inner, conversations, actor = _Queue(), _ThreadStore(), authenticated_user()
    conversations.rows["t1"] = object()
    asked: list[Any] = []

    def request_for(principal: Any) -> Any:
        asked.append(principal)
        return AuthedRequestFactory().post("/")

    queue = UnstoredQueue(inner, conversations, request_for)
    enqueue = sync_to_async(queue.enqueue)

    with pytest.raises(ThreadStoredError):
        await enqueue("run", {"thread_id": "t1"}, actor=actor)
    assert await enqueue("run", {"thread_id": "t2"}, actor=actor) == "f1"

    assert isinstance(queue, FiringQueue)
    assert inner.sent == [("run", {"thread_id": "t2"}, actor)]
    assert asked == [actor, actor]
    assert (queue.state("f1"), queue.state("f2")) == (FiringState.PENDING, None)
