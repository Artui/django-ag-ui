from __future__ import annotations

import datetime
import json
from types import SimpleNamespace
from typing import Annotated, Any

import django_service_specs as kernel
from django.contrib.auth.models import AnonymousUser
from django.db import models
from django.test import RequestFactory, override_settings
from django.urls import path
from django.urls.resolvers import RegexPattern, URLResolver
from django.utils.translation import gettext_lazy as _
from django_service_specs.validation.validator import Validator
from django_spec_mcp import MCPServer
from django_spec_mcp.config.build_mcp_config import build_mcp_config
from pydantic import Field
from pydantic_ai.models.test import TestModel

from django_ag_ui import ToolRegistry, tool
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.tools_view import ToolsView
from tests.authed_request_factory import AuthedRequestFactory


def _registry() -> ToolRegistry:
    reg = ToolRegistry()

    @tool(reg, summary="Look up a user")
    def find_user(email: str) -> dict[str, Any]:
        """Find a user by email."""
        return {}

    return reg


@override_settings(DJANGO_AG_UI={})
def test_get_returns_the_tool_catalog() -> None:
    view = ToolsView(_registry())
    response = view(AuthedRequestFactory().get("/agent/tools/"))
    assert response.status_code == 200
    assert json.loads(response.content) == [
        {"name": "find_user", "summary": "Look up a user", "description": "Find a user by email."},
    ]


class _Status(models.TextChoices):
    OPEN = "open", _("Open for orders")
    SHIPPED = "shipped", _("Shipped")


@override_settings(DJANGO_AG_UI={})
def test_an_entry_carries_its_summary_template_and_arguments() -> None:
    reg = ToolRegistry()

    @tool(reg, summary="Search orders", summary_template="Search orders for {query}")
    def search_orders(
        query: Annotated[str, Field(title="Search text")],
        status: _Status,
        since: datetime.date,
        cursor: Annotated[str, Field(json_schema_extra={"x-hidden": True})] = "",
    ) -> list[str]:
        """Search the order book."""
        return []

    response = ToolsView(reg)(AuthedRequestFactory().get("/agent/tools/"))
    assert json.loads(response.content) == [
        {
            "name": "search_orders",
            "summary": "Search orders",
            "summary_template": "Search orders for {query}",
            "description": "Search the order book.",
            "arguments": {
                "query": {"title": "Search text"},
                "status": {
                    "oneOf": [
                        {"const": "open", "title": "Open for orders"},
                        {"const": "shipped", "title": "Shipped"},
                    ]
                },
                "since": {"format": "date"},
                "cursor": {"x-hidden": True},
            },
        },
    ]


def test_non_get_is_rejected() -> None:
    response = ToolsView(ToolRegistry())(AuthedRequestFactory().post("/agent/tools/"))
    assert response.status_code == 405


def test_anonymous_is_rejected_by_default() -> None:
    # The plain factory builds no .user, so the request is anonymous and the catalog refuses it.
    response = ToolsView(_registry())(RequestFactory().get("/agent/tools/"))
    assert response.status_code == 401


@override_settings(DJANGO_AG_UI={})
def test_anonymous_is_served_when_authentication_is_waived() -> None:
    view = ToolsView(_registry(), require_authenticated=False)
    response = view(RequestFactory().get("/agent/tools/"))
    assert response.status_code == 200


@override_settings(DJANGO_AG_UI={})
def test_get_user_hook_opens_the_catalog() -> None:
    view = ToolsView(
        _registry(),
        get_user=lambda _request: SimpleNamespace(is_authenticated=True),
    )
    response = view(RequestFactory().get("/agent/tools/"))
    assert response.status_code == 200


def test_an_unauthenticated_non_get_is_401_not_405() -> None:
    """Authorization comes before the method check, as on the agent endpoint."""
    response = ToolsView(_registry())(RequestFactory().post("/agent/tools/"))
    assert response.status_code == 401


class _Rows(kernel.Presenter):
    def output(self) -> kernel.Output:
        return kernel.Output((kernel.OutputField("id", "integer"),))

    def present(self, value: Any) -> Any:
        return {"id": value["id"]}

    def presented(self, value: Any, context: kernel.PresentationContext | None) -> Any:
        return self.present(value)


def _rows_spec() -> kernel.SelectorSpec:
    return kernel.SelectorSpec(
        kind=kernel.SelectorKind.LIST,
        selector=lambda: [{"id": 1}],
        presenter=_Rows(),
        permissions=[kernel.Unrestricted()],
    )


def _manager() -> Any:
    return SimpleNamespace(is_authenticated=True, pk=2, username="boss", is_manager=True)


def _gated_server() -> MCPServer:
    server = MCPServer(
        name="gated",
        call_context_base=lambda request, token: {
            "is_manager": getattr(token.user, "is_manager", False)
        },
        tool_gate=lambda binding, context: (
            binding.name != "secret_rows" or bool(context.get("is_manager"))
        ),
    )
    server.register_tool(
        _rows_spec(), name="public_rows", description="Public rows.", paginate=True
    )
    server.register_tool(
        _rows_spec(), name="secret_rows", description="Secret rows.", paginate=True
    )
    return server


def _mounted(mcp_server: MCPServer, **policy: Any) -> Any:
    server = AGUIServer(ToolRegistry(), model=TestModel(), mcp_server=mcp_server, **policy)
    return (
        URLResolver(RegexPattern(r"^/"), [path("agent/", server.urls)])
        .resolve("/agent/tools/")
        .func
    )


def _names(response: Any) -> list[str]:
    return [entry["name"] for entry in json.loads(response.content)]


@override_settings(DJANGO_AG_UI={})
def test_a_gated_tool_is_kept_for_a_caller_who_may_see_it() -> None:
    request = RequestFactory().get("/agent/tools/")
    request.user = _manager()
    assert _names(_mounted(_gated_server())(request)) == ["public_rows", "secret_rows"]


@override_settings(DJANGO_AG_UI={})
def test_a_gated_tool_is_left_out_for_a_caller_it_is_hidden_from() -> None:
    response = _mounted(_gated_server())(AuthedRequestFactory().get("/agent/tools/"))
    assert response.status_code == 200
    assert _names(response) == ["public_rows"]


@override_settings(DJANGO_AG_UI={})
def test_the_get_user_hook_user_decides_what_is_listed() -> None:
    view = _mounted(_gated_server(), get_user=lambda _request: _manager())
    assert _names(view(RequestFactory().get("/agent/tools/"))) == ["public_rows", "secret_rows"]


@override_settings(DJANGO_AG_UI={})
def test_a_visitor_with_no_user_on_the_request_is_shown_the_public_tools() -> None:
    view = _mounted(_gated_server(), require_authenticated=False)
    response = view(RequestFactory().get("/agent/tools/"))
    assert response.status_code == 200
    assert _names(response) == ["public_rows"]


@override_settings(DJANGO_AG_UI={})
def test_a_visitor_with_a_user_of_none_is_shown_the_public_tools() -> None:
    view = _mounted(_gated_server(), require_authenticated=False)
    request = RequestFactory().get("/agent/tools/")
    request.user = None
    assert _names(view(request)) == ["public_rows"]


@override_settings(DJANGO_AG_UI={})
def test_an_anonymous_user_is_shown_the_public_tools() -> None:
    view = _mounted(_gated_server(), require_authenticated=False)
    request = RequestFactory().get("/agent/tools/")
    request.user = AnonymousUser()
    assert _names(view(request)) == ["public_rows"]


@override_settings(DJANGO_AG_UI={})
def test_a_server_with_no_gate_lists_the_same_tools_for_everyone() -> None:
    server = MCPServer(name="open")
    server.register_tool(
        _rows_spec(), name="public_rows", description="Public rows.", paginate=True
    )
    view = _mounted(server, require_authenticated=False)
    assert _names(view(RequestFactory().get("/agent/tools/"))) == ["public_rows"]
    assert _names(view(AuthedRequestFactory().get("/agent/tools/"))) == ["public_rows"]


def _clerk() -> Any:
    return SimpleNamespace(is_authenticated=True, pk=3, username="clerk", is_manager=False)


class _Staff(kernel.PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return bool(getattr(principal, "is_manager", False))


class _DueDate(Validator):
    def parameters(self, *, call_context: Any = None) -> Any:
        found = [kernel.Parameter("due", "string", format="date")]
        if (call_context or {}).get("boss"):
            found.append(kernel.Parameter("secret_until", "string", format="date"))
        return kernel.Parameters.of(*found)

    def validate(self, *args: Any, **kwargs: Any) -> Any:
        return {}


def _staffed_server(**config: Any) -> MCPServer:
    server = MCPServer(
        name="staffed",
        config=build_mcp_config(**config),
        call_context_base=lambda request, token: {"boss": getattr(token.user, "is_manager", False)},
    )
    open_spec = kernel.ServiceSpec(
        service=lambda **kwargs: {},
        validator=_DueDate(),
        permissions=[kernel.Unrestricted()],
        atomic=False,
    )
    closed_spec = kernel.ServiceSpec(
        service=lambda **kwargs: {}, permissions=[_Staff()], atomic=False
    )
    server.register_tool(open_spec, name="open", description="Open to all.")
    server.register_tool(closed_spec, name="closed", description="Staff only.")
    return server


def _listed(view: Any, user: Any) -> dict[str, list[str]]:
    request = RequestFactory().get("/agent/tools/")
    request.user = user
    entries = json.loads(view(request).content)
    return {entry["name"]: sorted(entry.get("arguments", {})) for entry in entries}


@override_settings(DJANGO_AG_UI={})
def test_a_listing_filtered_by_permissions_shows_each_caller_the_tools_they_may_call() -> None:
    view = _mounted(_staffed_server(filter_listings_by_permissions=True))

    assert list(_listed(view, _manager())) == ["open", "closed"]
    assert list(_listed(view, _clerk())) == ["open"]


@override_settings(DJANGO_AG_UI={})
def test_per_caller_tool_schemas_show_each_caller_the_arguments_they_may_pass() -> None:
    view = _mounted(_staffed_server(per_caller_tool_schemas=True))

    assert _listed(view, _manager())["open"] == ["due", "secret_until"]
    assert _listed(view, _clerk())["open"] == ["due"]


@override_settings(DJANGO_AG_UI={})
def test_the_gate_reads_the_request_the_catalog_is_asked_over() -> None:
    server = MCPServer(
        name="tiered",
        call_context_base=lambda request, token: {"tier": request.headers.get("X-Tier")},
        tool_gate=lambda binding, context: (
            binding.name != "gold_rows" or context.get("tier") == "gold"
        ),
    )
    server.register_tool(_rows_spec(), name="gold_rows", description="Gold.", paginate=True)
    view = _mounted(server)

    gold = RequestFactory().get("/agent/tools/", headers={"X-Tier": "gold"})
    plain = RequestFactory().get("/agent/tools/")
    gold.user = plain.user = _manager()

    assert _names(view(gold)) == ["gold_rows"]
    assert _names(view(plain)) == []
