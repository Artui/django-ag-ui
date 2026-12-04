from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django_spec_agents.connectors import connector_toolsets
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY
from pydantic_ai import RunContext
from pydantic_ai.toolsets import (
    AbstractToolset,
    CombinedToolset,
    DynamicToolset,
    ToolsetTool,
    WrapperToolset,
)

from django_ag_ui.connectors.types.connector_mount import ConnectorMount


@dataclass
class RunConnectors:
    """One run's connector toolsets, the connector each offered tool came from, and with
    `views=True` each connector's view `connectDomains` by id (else `views` stays `None`).
    """

    mount: ConnectorMount
    request: HttpRequest
    claimed: Collection[str]
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)
    views: dict[str, list[str]] | None = None

    def __post_init__(self) -> None:
        if self.mount.views:
            self.views = {}

    def toolset(self) -> AbstractToolset[Any]:
        """A toolset resolving the caller's connectors when the run starts, off the event loop."""
        return DynamicToolset(self._build, per_run_step=False, id="ag_ui-connectors")

    async def _build(self, ctx: RunContext[Any]) -> AbstractToolset[Any]:
        built, names = await sync_to_async(self._resolve, thread_sensitive=True)()
        recording = _Recording(CombinedToolset(built), names=names, calls=self.calls)
        return await recording.for_run(ctx)

    def _resolve(self) -> tuple[list[AbstractToolset[Any]], dict[str, dict[str, Any]]]:
        rows = list(self.mount.policy.visible(self.request))
        listed = _Listed(self.mount.policy, rows)
        built = connector_toolsets(listed, self.request, self.mount.store, claimed=self.claimed)
        if self.views is not None:
            for row in rows:
                domains = self.mount.view_connect_domains(self.request, row)
                self.views[str(row.pk)] = list(domains)
        return built, {str(row.pk): self._provenance(row) for row in rows}

    def _provenance(self, row: Any) -> dict[str, Any]:
        return {
            "name": row.name,
            "editable": self.mount.policy.can_write(self.request, row),
            "sharedCredential": row.shared_credential,
        }


@dataclass
class _Recording(WrapperToolset[Any]):
    names: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        tools = await self.wrapped.get_tools(ctx)
        for name, tool in tools.items():
            marker = (tool.tool_def.metadata or {})[CONNECTOR_METADATA_KEY]
            known = self.names[marker["id"]]
            self.calls[name] = {
                "id": marker["id"],
                "name": known["name"],
                "host": marker["host"],
                "editable": known["editable"],
                "sharedCredential": known["sharedCredential"],
            }
        return tools


class _Listed:
    """The consumer's policy, answering `visible` from rows already read once for this run."""

    def __init__(self, policy: Any, rows: Iterable[Any]) -> None:
        self.policy = policy
        self.rows = list(rows)

    def visible(self, request: HttpRequest) -> Iterable[Any]:
        return self.rows

    def can_write(self, request: HttpRequest, connector: Any) -> bool:
        return self.policy.can_write(request, connector)

    def new_connector(self, request: HttpRequest) -> Any:
        return self.policy.new_connector(request)

    def can_always_allow(self, request: HttpRequest, connector: Any, tool_name: str) -> bool:
        return self.policy.can_always_allow(request, connector, tool_name)


__all__ = ["RunConnectors"]
