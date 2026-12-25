from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import Any, cast

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django_spec_agents.connectors import ConnectorToolset, connector_toolsets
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
from django_ag_ui.connectors.utils import credential_is_shared

_logger = logging.getLogger("django_ag_ui.connectors")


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
    needs_connect: dict[str, dict[str, Any]] = field(default_factory=dict)
    _rows: dict[str, Any] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.mount.views:
            self.views = {}

    def toolset(self) -> AbstractToolset[Any]:
        """A toolset resolving the caller's connectors when the run starts, off the event loop."""
        return DynamicToolset(self._build, per_run_step=False, id="ag_ui-connectors")

    async def _build(self, ctx: RunContext[Any]) -> AbstractToolset[Any]:
        built, names = await sync_to_async(self._resolve, thread_sensitive=True)()
        recording = _Recording(
            CombinedToolset(built),
            names=names,
            calls=self.calls,
            views=self.views,
            needs_connect=self.needs_connect,
            domains=self._domains,
        )
        return await recording.for_run(ctx)

    def _resolve(self) -> tuple[list[AbstractToolset[Any]], dict[str, dict[str, Any]]]:
        rows = list(self.mount.policy.visible(self.request))
        listed = _Listed(self.mount.policy, rows)
        built = connector_toolsets(listed, self.request, self.mount.store, claimed=self.claimed)
        self._rows = {str(row.pk): row for row in rows}
        return built, {str(row.pk): self._provenance(row) for row in rows}

    def _domains(self, connector_id: str) -> list[str]:
        """The `connectDomains` of an offering connector; a callable that raises gives none."""
        try:
            return list(self.mount.view_connect_domains(self.request, self._rows[connector_id]))
        except Exception:
            _logger.exception("The view domains of connector %s could not be read.", connector_id)
            return []

    def _provenance(self, row: Any) -> dict[str, Any]:
        return {
            "name": row.name,
            "editable": self.mount.policy.can_write(self.request, row),
            "sharedCredential": credential_is_shared(row),
        }


@dataclass
class _Recording(WrapperToolset[Any]):
    names: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)
    views: dict[str, list[str]] | None = None
    needs_connect: dict[str, dict[str, Any]] = field(default_factory=dict)
    domains: Callable[[str], list[str]] = field(kw_only=True)

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        tools = await self.wrapped.get_tools(ctx)
        for leaf in cast("CombinedToolset[Any]", self.wrapped).toolsets:
            if isinstance(leaf, ConnectorToolset) and leaf.left == "not_connected":
                self.needs_connect[leaf.connector_id] = self._named(leaf.connector_id, leaf.host)
        for name, tool in tools.items():
            marker = (tool.tool_def.metadata or {})[CONNECTOR_METADATA_KEY]
            self.calls[name] = self._named(marker["id"], marker["host"])
            if self.views is not None and marker["id"] not in self.views:
                self.views[marker["id"]] = await sync_to_async(self.domains, thread_sensitive=True)(
                    marker["id"]
                )
        return tools

    def _named(self, connector_id: str, host: str) -> dict[str, Any]:
        known = self.names[connector_id]
        return {
            "id": connector_id,
            "name": known["name"],
            "host": host,
            "editable": known["editable"],
            "sharedCredential": known["sharedCredential"],
        }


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
