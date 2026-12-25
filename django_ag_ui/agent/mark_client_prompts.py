from __future__ import annotations

from dataclasses import asdict
from typing import Any

from pydantic_ai import ModelRequestNode, RunContext
from pydantic_ai.capabilities import AbstractCapability

from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.types.client_prompt import ClientPrompt


class MarkClientPrompts(AbstractCapability[Any]):
    """Records the posted prompts again, for the step snapshots, on a request made of two: a run
    that starts on two requests in a row merges them, which drops their metadata.
    """

    def __init__(self) -> None:
        self._held: dict[int, tuple[Any, ClientPrompt]] = {}

    async def before_run(self, ctx: RunContext[Any]) -> None:
        # Before the merge, which keeps the parts themselves.
        for message in ctx.messages:
            if record := (message.metadata or {}).get(ClientPrompt.KEY):
                named = [{**one, "run_id": one.get("run_id") or ctx.run_id} for one in record]
                message.metadata = {**(message.metadata or {}), ClientPrompt.KEY: named}
            for part, prompt in client_prompts_of(message):
                if prompt is not None:
                    self._held[id(part)] = part, prompt

    async def before_node_run(self, ctx: RunContext[Any], *, node: Any) -> Any:
        request = [node.request] if isinstance(node, ModelRequestNode) else []
        for message in [*ctx.messages, *request]:
            if ClientPrompt.KEY in (message.metadata or {}):
                continue
            prompts = [self._held[id(p)][1] for p in message.parts if id(p) in self._held]
            if prompts:
                mark = {ClientPrompt.KEY: [asdict(prompt) for prompt in prompts]}
                message.metadata = {**(message.metadata or {}), **mark}
        return node


__all__ = ["MarkClientPrompts"]
