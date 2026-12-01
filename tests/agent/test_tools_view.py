from __future__ import annotations

import datetime
import json
from typing import Annotated, Any

from django.db import models
from django.test import RequestFactory, override_settings
from django.utils.translation import gettext_lazy as _
from pydantic import Field

from django_ag_ui import ToolRegistry, tool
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
    from types import SimpleNamespace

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
