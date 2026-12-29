from __future__ import annotations

from typing import Any

from django.db import models
from django.http import HttpRequest
from django_spec_agents.connectors import Credential

from tests.connectorapp.models import TenantConnector
from tests.raise_quoting_a_key import raise_quoting_a_key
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
        self.held[(connector.pk, getattr(user, "pk", None))] = credential

    async def revoke(self, connector: models.Model, user: Any) -> None:
        key = (connector.pk, getattr(user, "pk", None))
        self.revoked.append(key)
        self.held.pop(key, None)

    async def revoke_all(self, connector: models.Model) -> None:
        for key in [key for key in self.held if key[0] == connector.pk]:
            self.revoked.append(key)
            del self.held[key]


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


class BrokenStore(MemoryStore):
    """A store whose read raises for the connectors named in ``broken``, quoting a URL."""

    def __init__(self, *broken: Any) -> None:
        super().__init__()
        self.broken = {row.pk for row in broken}

    async def get(self, connector: models.Model, user: Any) -> Credential | None:
        if connector.pk in self.broken:
            raise_quoting_a_key()
        return await super().get(connector, user)
