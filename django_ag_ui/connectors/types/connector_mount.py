from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django_spec_agents.connectors import AuthorizationFlow, ConnectorPolicy, CredentialStore


@dataclass(frozen=True)
class ConnectorMount:
    """What `AGUIServer(connectors=)` takes: who sees and writes which connectors (`policy`),
    where each user's credential lives (`store`), and how a user authorizes one (`flow`).
    """

    policy: ConnectorPolicy[Any]
    store: CredentialStore
    flow: AuthorizationFlow


__all__ = ["ConnectorMount"]
