from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from typing import Any

from pydantic_ai import ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, ModelRequest

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.drop_lone_results import drop_lone_results
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.persistence.types.host_change import HostChange

_LISTS = (ThreadPrompt.KEY, HostChange.KEY)


class MarkClientPrompts(AbstractCapability[Any]):
    """Records the thread's prompts, and a host's changes to it, for the step snapshots. It records
    those of a merged request again: a run that starts on two in a row merges them, less metadata.
    """

    def __init__(
        self, thread: Sequence[ThreadPrompt] | None, told: Mapping[str, str | None] | None = None
    ) -> None:
        self._thread = None if thread is None else [asdict(prompt) for prompt in thread]
        self._lists: dict[str, Any] = {}
        if self._thread is not None:
            self._lists[ThreadPrompt.KEY] = self._thread
        if told:
            self._lists[HostChange.KEY] = dict(told)
        self._held: dict[int, tuple[Any, ClientPrompt]] = {}

    async def before_run(self, ctx: RunContext[Any]) -> None:
        for message in ctx.messages:
            # Where the thread's prompts are recorded, one with no record is not the client's.
            if self._thread is not None and ClientPrompt.KEY not in (message.metadata or {}):
                continue
            for part, prompt in client_prompts_of(message):
                if prompt is not None:
                    self._held[id(part)] = part, prompt

    async def before_node_run(self, ctx: RunContext[Any], *, node: Any) -> Any:
        drop_lone_results(ctx.messages)
        self._mark(ctx.messages)
        # A request not sent yet is in no history, and a compaction may keep nothing before it.
        if isinstance(node, ModelRequestNode) and self._lists:
            node.request.metadata = {**(node.request.metadata or {}), **self._lists}
        return node

    def _mark(self, messages: Sequence[ModelMessage]) -> None:
        last = next((m for m in reversed(messages) if isinstance(m, ModelRequest)), None)
        # The list of the run before is not this one's, and a snapshot needs no earlier list.
        for message in messages:
            held = message.metadata or {}
            if any(key in held for key in _LISTS):
                message.metadata = {k: v for k, v in held.items() if k not in _LISTS}
        if last is not None and self._lists:
            last.metadata = {**(last.metadata or {}), **self._lists}
        for message in messages:
            if ClientPrompt.KEY in (message.metadata or {}):
                continue
            prompts = [self._held[id(p)][1] for p in message.parts if id(p) in self._held]
            if prompts:
                mark = {ClientPrompt.KEY: [asdict(prompt) for prompt in prompts]}
                message.metadata = {**(message.metadata or {}), **mark}


__all__ = ["MarkClientPrompts"]
