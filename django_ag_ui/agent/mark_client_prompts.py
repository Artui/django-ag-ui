from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from pydantic_ai import ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, ModelRequest

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


class MarkClientPrompts(AbstractCapability[Any]):
    """Records the thread's prompts for the step snapshots, and again those of a request made of
    two: a run that starts on two requests in a row merges them, which drops their metadata.
    """

    def __init__(self, thread: Sequence[ThreadPrompt] | None) -> None:
        self._thread = None if thread is None else [asdict(prompt) for prompt in thread]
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
        self._mark(ctx.messages)
        # A request not sent yet is in no history, and a compaction may keep nothing before it.
        if isinstance(node, ModelRequestNode) and self._thread is not None:
            node.request.metadata = {
                **(node.request.metadata or {}),
                ThreadPrompt.KEY: self._thread,
            }
        return node

    def _mark(self, messages: Sequence[ModelMessage]) -> None:
        last = next((m for m in reversed(messages) if isinstance(m, ModelRequest)), None)
        # The list of the run before is not this one's, and a snapshot needs no earlier list.
        for message in messages:
            if ThreadPrompt.KEY in (message.metadata or {}):
                held = message.metadata or {}
                message.metadata = {k: v for k, v in held.items() if k != ThreadPrompt.KEY}
        if last is not None and self._thread is not None:
            last.metadata = {**(last.metadata or {}), ThreadPrompt.KEY: self._thread}
        for message in messages:
            if ClientPrompt.KEY in (message.metadata or {}):
                continue
            prompts = [self._held[id(p)][1] for p in message.parts if id(p) in self._held]
            if prompts:
                mark = {ClientPrompt.KEY: [asdict(prompt) for prompt in prompts]}
                message.metadata = {**(message.metadata or {}), **mark}


__all__ = ["MarkClientPrompts"]
