from __future__ import annotations

from collections.abc import Iterable
from ipaddress import IPv4Address, IPv6Address, ip_address

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.http import HttpRequest
from django_spec_agents.connectors import AbstractConnector, ConnectorPolicy, UrlPolicy

from tests.skillapp.models import Member, Tenant


class FakeDnsPolicy(UrlPolicy):
    """``inside.example`` resolves to a private address, every other name to a public one."""

    def resolve(self, host: str, port: int) -> tuple[IPv4Address | IPv6Address, ...]:
        return (ip_address("10.0.0.7" if host == "inside.example" else "93.184.216.34"),)


class TenantConnector(AbstractConnector):
    """A personal connector has an ``owner``; a team one has none and only an admin writes it."""

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE
    )

    @classmethod
    def connector_policy(cls) -> TenantConnectorPolicy:
        return TenantConnectorPolicy()

    @classmethod
    def url_policy(cls) -> UrlPolicy:
        return FakeDnsPolicy()


class TenantConnectorPolicy(ConnectorPolicy[TenantConnector]):
    def visible(self, request: HttpRequest) -> Iterable[TenantConnector]:
        member = Member.objects.get(user=request.user)
        mine = Q(owner=request.user) | Q(owner__isnull=True)
        return TenantConnector.objects.filter(mine, tenant=member.tenant).order_by(
            F("owner").asc(nulls_last=True), "pk"
        )

    def can_write(self, request: HttpRequest, connector: TenantConnector) -> bool:
        member = Member.objects.get(user=request.user)
        if connector.tenant_id != member.tenant_id:
            return False
        own = connector.owner_id == request.user.pk
        return own or (connector.owner_id is None and member.is_admin)

    def new_connector(self, request: HttpRequest) -> TenantConnector:
        member = Member.objects.get(user=request.user)
        return TenantConnector(tenant=member.tenant, owner=request.user)

    def can_always_allow(
        self, request: HttpRequest, connector: TenantConnector, tool_name: str
    ) -> bool:
        return connector.owner_id is not None
