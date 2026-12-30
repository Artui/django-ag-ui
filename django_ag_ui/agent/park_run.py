from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from django_spec_agents import X_CONFIRM_KEY, ToolGuard, WaitingConnector, build_run_waiting
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.tools import DeferredToolRequests, ToolDefinition


class ParkRun(AbstractCapability[Any]):
    """Keeps one run's tool definitions, to say what the run waits on if it ends deferred.

    ``client_tools`` are the browser's own, whose calls a connected client answers itself.
    ``connector_calls`` is the run's connector stamp for each tool name, filled as it goes.
    """

    def __init__(
        self,
        *,
        guard: ToolGuard,
        prompts: Mapping[str, str],
        client_tools: Collection[str] = (),
        connector_calls: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> None:
        self._guard = guard
        self._prompts = prompts
        self._client_tools = frozenset(client_tools)
        # Not `or {}`: the run's own mapping is still empty here.
        self._connector_calls = {} if connector_calls is None else connector_calls
        self._defs: dict[str, ToolDefinition] = {}

    async def prepare_tools(
        self, ctx: RunContext[Any], tool_defs: list[ToolDefinition]
    ) -> list[ToolDefinition]:
        self._defs.update((tool_def.name, tool_def) for tool_def in tool_defs)
        return tool_defs

    def waiting(self, output: DeferredToolRequests) -> tuple[RunWaiting, ...]:
        """Every deferred call the run parks on, approvals first; empty if it does not park."""
        calls = [call for call in output.calls if call.tool_name not in self._client_tools]
        return tuple(self._waiting_on(output, call) for call in [*output.approvals, *calls])

    def _waiting_on(self, output: DeferredToolRequests, call: ToolCallPart) -> RunWaiting:
        name = call.tool_name
        tool_def = self._defs.get(name, ToolDefinition(name=name))
        # Stored, as only the asking call can word it; a non-string would fail the thread list.
        own = output.metadata.get(call.tool_call_id, {}).get(X_CONFIRM_KEY)
        summary = own if isinstance(own, str) and own.strip() else self._prompts.get(name) or name
        stamp = self._connector_calls.get(name)
        return build_run_waiting(
            output,
            call.tool_call_id,
            summary=summary,
            destructive=self._guard.requires_approval(tool_def),
            connector=None if stamp is None else _waiting_connector(stamp),
        )


def _waiting_connector(stamp: Mapping[str, Any]) -> WaitingConnector:
    """The live stream's connector stamp, as the run store keeps it."""
    return WaitingConnector(
        id=stamp["id"],
        name=stamp["name"],
        host=stamp["host"],
        editable=stamp["editable"],
        shared_credential=stamp["sharedCredential"],
        can_always_allow=stamp.get("canAlwaysAllow"),
    )


__all__ = ["ParkRun"]
