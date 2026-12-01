from __future__ import annotations

from typing import Any

from django.db import models
from django.http import HttpRequest
from django_spec_agents.connectors import Credential

from tests.connectorapp.models import TenantConnector
from tests.skillapp.models import Tenant


def connector(tenant: Tenant, name: str, owner: Any = None, **fields: Any) -> TenantConnector:
    fields.setdefault("url", f"https://{name.lower().replace(' ', '-')}.example/mcp")
    return TenantConnector.objects.create(tenant=tenant, owner=owner, name=name, **fields)


class MemoryStore:
    """A credential store in a dict, keyed on the connector's pk and the user's."""

    def __init__(self) -> None:
        self.held: dict[tuple[Any, Any], Credential] = {}
        self.revoked: list[tuple[Any, Any]] = []

    async def get(self, connector: models.Model, user: Any) -> Credential | None:
        return self.held.get((connector.pk, getattr(user, "pk", None)))

    async def save(self, connector: models.Model, user: Any, credential: Credential) -> None:
        self.held[(connector.pk, user.pk)] = credential

    async def revoke(self, connector: models.Model, user: Any) -> None:
        self.revoked.append((connector.pk, user.pk))
        self.held.pop((connector.pk, user.pk), None)


class FakeFlow:
    """Redirects to ``redirect`` (a form field when ``None``); completes to a token."""

    def __init__(self, redirect: str | None = "https://auth.example/authorize?state=s") -> None:
        self.redirect = redirect
        self.fail = False

    async def begin(self, request: HttpRequest, connector: models.Model) -> str | None:
        return self.redirect

    async def complete(self, request: HttpRequest, connector: models.Model) -> Credential:
        if self.fail:
            raise ValueError("the state did not match: secret detail")
        return f"token-for-{connector.pk}"
