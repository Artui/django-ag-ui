from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from django.http import StreamingHttpResponse
from django.test import RequestFactory
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_inbound_queue import DefaultInboundQueue
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.models.function import AgentInfo, FunctionModel

from django_ag_ui import AGUIServer, ToolRegistry
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agentapp.models import TeamWork


@dataclass
class _Deps(AbstractCapability[Any]):
    """Records the deps of every run."""

    seen: list[Any]

    async def for_run(self, ctx: Any) -> AbstractCapability[Any]:
        self.seen.append(ctx.deps)
        return self


class TeamMount:
    """The mount ``helper`` over the store app, recording each run's deps and offered tools."""

    def __init__(self, **options: Any) -> None:
        self.ran: list[Any] = []
        self.offered: list[list[str]] = []
        self.told: list[str] = []
        self.queue = DefaultInboundQueue()
        capabilities = [_Deps(self.ran), *options.pop("capabilities", [])]
        defaults: dict[str, Any] = {
            "model": FunctionModel(stream_function=self._answer),
            "csrf_exempt": True,
            "conversation_store": DefaultConversationStore(),
            "run_store": DefaultRunStore(),
            "step_store": DefaultStepStore,
            "config": build_ag_ui_config(heartbeat_seconds=0),
            "id": "helper",
            "inbound_queue": self.queue,
            "work_items": TeamWork,
            "capabilities": capabilities,
        }
        self.server = AGUIServer(
            options.pop("registry", None) or ToolRegistry(), **(defaults | options)
        )

    async def _answer(self, messages: list[Any], info: AgentInfo) -> Any:
        self.offered.append(sorted(tool.name for tool in info.function_tools))
        self.told.append(info.instructions or "")
        yield "done"

    @property
    def acted_as(self) -> list[tuple[tuple[str, str], ...]]:
        """The chain each run acted as, ``()`` for the person alone."""
        return [deps.chain for deps in self.ran]

    async def turn(
        self,
        user: Any,
        thread_id: str,
        *messages: Any,
        run_id: str = "r1",
        fork: str | None = None,
    ) -> Any:
        """Post a turn as ``user``, forking run ``fork`` if given; answer its body or refusal."""
        route, at = ("endpoint", {}) if fork is None else ("fork", {"resume_from": fork})
        view = next(p for p in self.server.urls[0] if p.name == route).callback
        body = {
            "threadId": thread_id,
            "runId": run_id,
            "state": {},
            "messages": messages or [{"id": "u1", "role": "user", "content": "go on"}],
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        request = RequestFactory().post("/", json.dumps(body), content_type="application/json")
        request.user = user
        response = await view(request, **at)
        if not isinstance(response, StreamingHttpResponse):
            return response
        chunks = [c if isinstance(c, str) else c.decode() async for c in response.streaming_content]
        return "".join(chunks)

    async def keep(
        self, user: Any, thread_id: str, *chain: tuple[str, Any], parent: ThreadRef | None = None
    ) -> None:
        """Store a thread of ``user`` that acts as ``chain``."""
        links = [[kind, str(key)] for kind, key in chain]
        root = parent or ThreadRef(thread_id, "helper")
        lineage = ChildLineageRecord(root, 1, None, chain=links)
        kept = Conversation(thread_id, owner_id=str(user.pk), parent=parent, lineage=lineage)
        await DefaultConversationStore().save(kept, request=self.server.headless_request(user))


__all__ = ["TeamMount"]
