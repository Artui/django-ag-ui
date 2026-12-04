from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_spec_agents.connectors import AuthorizationFlow, ConnectorPolicy, CredentialStore


def _no_domains(request: HttpRequest, connector: Any) -> list[str]:
    return []


@dataclass(frozen=True)
class ConnectorMount:
    """What `AGUIServer(connectors=)` takes: the `policy`, credential `store`, authorization `flow`
    and callback page origin; `views=True` shows connectors' MCP Apps views, each allowed to
    fetch only the origins `view_connect_domains(request, connector)` lists. See Connectors.
    """

    policy: ConnectorPolicy[Any]
    store: CredentialStore
    flow: AuthorizationFlow
    callback_origin: str | None = None
    views: bool = False
    view_connect_domains: Callable[[HttpRequest, Any], list[str]] = _no_domains

    def __post_init__(self) -> None:
        if self.callback_origin is not None and not _is_origin(self.callback_origin):
            raise ImproperlyConfigured(
                f"ConnectorMount callback_origin must be one http(s) origin such as "
                f"'https://app.example', not {self.callback_origin!r}."
            )


def _is_origin(value: str) -> bool:
    parts = urlsplit(value)
    try:
        _ = parts.port
    except ValueError:
        return False
    bare = not (parts.path or parts.query or parts.fragment or "@" in parts.netloc)
    return parts.scheme in ("http", "https") and bool(parts.hostname) and bare


__all__ = ["ConnectorMount"]
