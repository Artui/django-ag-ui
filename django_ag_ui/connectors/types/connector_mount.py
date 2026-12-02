from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django_spec_agents.connectors import AuthorizationFlow, ConnectorPolicy, CredentialStore


@dataclass(frozen=True)
class ConnectorMount:
    """What `AGUIServer(connectors=)` takes: who sees and writes which connectors (`policy`),
    where each user's credential lives (`store`), how a user authorizes one (`flow`), and the
    one origin the callback page posts to (`callback_origin`, else the request's own).
    """

    policy: ConnectorPolicy[Any]
    store: CredentialStore
    flow: AuthorizationFlow
    callback_origin: str | None = None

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
