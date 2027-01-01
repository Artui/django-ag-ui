from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from django.contrib.auth.models import User
from django.http import HttpRequest
from django.test import RequestFactory
from django_spec_agents.registry.tool_registry import ToolRegistry
from jsonschema import Draft202012Validator
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer, tool
from tests.agentapp.models import DeskAgent

_SCHEMA = json.loads(
    (Path(__file__).parent.parent / "fixtures/contract/named-agents.schema.json").read_text()
)
DRAFT = {"name": "Weekly report", "description": "Sums up.", "instructions": "Be brief."}


class BareDeskPolicy:
    """Everyone sees an agent, staff write it, and no optional method is there."""

    def visible(self, request: HttpRequest) -> Iterable[DeskAgent]:
        return DeskAgent.objects.exclude(handle__startswith="hidden").order_by("pk")

    def can_mention(self, request: HttpRequest, agent: DeskAgent) -> bool:
        return not agent.handle.startswith("quiet")

    def can_delegate(self, chain: Any, agent: DeskAgent) -> bool:
        return True

    def can_write(self, request: HttpRequest, agent: DeskAgent) -> bool:
        return request.user.is_staff

    def sponsor_valid(self, agent: DeskAgent) -> bool:
        return agent.sponsor.last_name != "Gone"


class DeskPolicy(BareDeskPolicy):
    """Staff create too, and a superuser among them sets the limits."""

    def new_agent(self, request: HttpRequest) -> DeskAgent | None:
        return DeskAgent(sponsor=request.user) if request.user.is_staff else None

    def provision(self, request: HttpRequest, agent: DeskAgent) -> None:
        agent.identity_key = User.objects.create_user(f"bot-{agent.handle}").username

    def can_set_limits(self, request: HttpRequest, agent: DeskAgent) -> bool:
        return request.user.is_superuser


def desk_agent(handle: str, sponsor: User | None = None, **fields: Any) -> DeskAgent:
    User.objects.create_user(f"bot-{handle}")
    fields.setdefault("agent_id", "helper")
    return DeskAgent.objects.create(
        handle=handle, sponsor=sponsor, identity_key=f"bot-{handle}", **fields
    )


def registry() -> ToolRegistry:
    made = ToolRegistry()

    @tool(made)
    def list_invoices() -> str:
        """Reads the invoices."""
        return "none"

    @tool(made, destructive=True)
    def send_reminder() -> str:
        """Sends a reminder."""
        return "sent"

    return made


def desk_server(**options: Any) -> AGUIServer:
    options = {"named_agents": DeskAgent, "named_agent_editor": True, "id": "helper"} | options
    return AGUIServer(registry(), model=TestModel(), **options)


def send(
    user: Any, method: str = "get", body: Any = None, *, to: Any = None, **options: Any
) -> Any:
    """What the mount answers below ``named-agents/``; ``to`` is an agent, or the id to ask for."""
    path = "named-agents/" if to is None else f"named-agents/{getattr(to, 'pk', to)}/"
    patterns, _, _ = desk_server(**options).urls
    match = next((hit for each in patterns if (hit := each.resolve(path))), None)
    assert match is not None, f"{path} is not served"
    data = {} if body is None else {"data": json.dumps(body), "content_type": "application/json"}
    request = getattr(RequestFactory(), method)(f"/{path}", **data)
    request.user = user
    return match.func(request, **match.kwargs)


def answered(response: Any, status: int = 200) -> dict[str, Any]:
    """The JSON of an answer, held to the contract's schema for its status."""
    assert response.status_code == status, response.content
    body = json.loads(response.content)
    conflict = "needsSponsor" if status == 409 else "error"
    entry = ("list" if "agents" in body else "agent") if status < 400 else conflict
    schema = {"$ref": f"#/$defs/{entry}", "$defs": _SCHEMA["$defs"]}
    Draft202012Validator(schema).validate(body)
    return body


def rows(user: Any, **options: Any) -> dict[str, dict[str, Any]]:
    """The listed agents by handle."""
    return {row["handle"]: row for row in answered(send(user, **options))["agents"]}


__all__ = [
    "DRAFT",
    "BareDeskPolicy",
    "DeskPolicy",
    "answered",
    "desk_agent",
    "desk_server",
    "registry",
    "rows",
    "send",
]
