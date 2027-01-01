from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from typing import Any, cast

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django_spec_agents.connectors import (
    ApprovedTool,
    ConnectorToolset,
    connector_can_always_allow,
    connector_toolsets,
    connector_unavailable_reason,
    snapshot_tool,
)
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY
from django_spec_agents.utils import sync_answer
from pydantic_ai import RunContext
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import (
    AbstractToolset,
    CombinedToolset,
    DynamicToolset,
    ToolsetTool,
    WrapperToolset,
)

from django_ag_ui.agent.describe_error import describe_error
from django_ag_ui.connectors.types.connector_mount import ConnectorMount
from django_ag_ui.connectors.utils import credential_is_shared

_logger = logging.getLogger("django_ag_ui.connectors")


@dataclass
class RunConnectors:
    """One run's connector toolsets, and what each offered tool and view is stamped with.
    `stamps=False` asks about no always-allow; `views` stays `None` unless the mount has views.
    """

    mount: ConnectorMount
    request: HttpRequest
    claimed: Collection[str]
    stamps: bool = True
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
            always_allow=self._always_allow,
        )
        return await recording.for_run(ctx)

    def _resolve(self) -> tuple[list[AbstractToolset[Any]], dict[str, dict[str, Any]]]:
        rows = list(self.mount.policy.visible(self.request))
        listed = _Listed(self.mount.policy, rows)
        built = connector_toolsets(listed, self.request, self.mount.store, claimed=self.claimed)
        listed.built()
        self._rows = {str(row.pk): row for row in rows}
        return built, {str(row.pk): self._provenance(row) for row in rows}

    def _domains(self, connector_id: str) -> list[str]:
        """The `connectDomains` of an offering connector; a callable that raises gives none."""
        try:
            return list(self.mount.view_connect_domains(self.request, self._rows[connector_id]))
        except Exception as error:
            message = "The view domains of connector %s could not be read: %s."
            _logger.error(message, connector_id, describe_error(error))
            return []

    def _always_allow(self, connector_id: str, tool: ApprovedTool) -> dict[str, bool]:
        """A tool's `canAlwaysAllow`; a policy that raises leaves it out, for the write to say."""
        if not self.stamps:
            return {}
        row = self._rows[connector_id]
        try:
            allowed = connector_can_always_allow(self.mount.policy, self.request, row, tool)
        except Exception as error:
            _logger.error(
                "Whether %s of connector %s may be always allowed could not be read: %s.",
                tool.name,
                row.name,
                describe_error(error),
            )
            return {}
        return {"canAlwaysAllow": allowed}

    def _provenance(self, row: Any) -> dict[str, Any]:
        return {
            "name": row.name,
            "editable": sync_answer(self.mount.policy.can_write(self.request, row)),
            "sharedCredential": credential_is_shared(row),
        }


@dataclass
class _Recording(WrapperToolset[Any]):
    names: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)
    views: dict[str, list[str]] | None = None
    needs_connect: dict[str, dict[str, Any]] = field(default_factory=dict)
    domains: Callable[[str], list[str]] = field(kw_only=True)
    always_allow: Callable[[str, ApprovedTool], dict[str, bool]] = field(kw_only=True)
    answers: dict[str, dict[str, bool]] = field(default_factory=dict)

    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        tools = await self.wrapped.get_tools(ctx)
        for leaf in cast("CombinedToolset[Any]", self.wrapped).toolsets:
            if isinstance(leaf, ConnectorToolset) and leaf.left == "not_connected":
                self.needs_connect[leaf.connector_id] = self._named(leaf.connector_id, leaf.host)
        markers = {
            name: (tool.tool_def.metadata or {})[CONNECTOR_METADATA_KEY]
            for name, tool in tools.items()
        }
        unasked = {name: marker for name, marker in markers.items() if name not in self.answers}
        if unasked:
            live = {name: tools[name].tool_def for name in unasked}
            await sync_to_async(self._ask, thread_sensitive=True)(unasked, live)
        for name, marker in markers.items():
            self.calls[name] = {
                **self._named(marker["id"], marker["host"]),
                **self.answers[name],
            }
            if self.views is not None and marker["id"] not in self.views:
                self.views[marker["id"]] = await sync_to_async(self.domains, thread_sensitive=True)(
                    marker["id"]
                )
        return tools

    def _ask(self, markers: dict[str, dict[str, str]], live: dict[str, ToolDefinition]) -> None:
        """Once a run, as the save would: the live tool by the server's own name. It may query."""
        for name, marker in markers.items():
            if self.names[marker["id"]]["editable"]:
                server_name = name.removeprefix(f"{marker['prefix']}__")
                self.answers[name] = self.always_allow(
                    marker["id"], snapshot_tool(replace(live[name], name=server_name))
                )
            else:
                self.answers[name] = {"canAlwaysAllow": False}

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
    """The consumer's policy, answering `visible` from one read until the run is built."""

    def __init__(self, policy: Any, rows: Iterable[Any]) -> None:
        self.policy = policy
        self.rows: list[Any] | None = list(rows)

    def built(self) -> None:
        """`visible` asked from here on is about one call, so the policy answers it afresh."""
        self.rows = None

    def visible(self, request: HttpRequest) -> Iterable[Any]:
        return self.policy.visible(request) if self.rows is None else self.rows

    @property
    def recheck_call(self) -> Any:
        """The policy's own; one without it raises here, which `getattr` reads as absent."""
        return self.policy.recheck_call

    @property
    def can_always_allow_tool(self) -> Any:
        """As `recheck_call`: were it always here, the kernel would ask a policy that has none."""
        return self.policy.can_always_allow_tool

    def unavailable_reason(self, request: HttpRequest, connector: Any) -> str | None:
        return connector_unavailable_reason(self.policy, request, connector)

    def can_write(self, request: HttpRequest, connector: Any) -> bool:
        return sync_answer(self.policy.can_write(request, connector))

    def new_connector(self, request: HttpRequest) -> Any:
        return self.policy.new_connector(request)

    def can_always_allow(self, request: HttpRequest, connector: Any, tool_name: str) -> bool:
        return sync_answer(self.policy.can_always_allow(request, connector, tool_name))


__all__ = ["RunConnectors"]
