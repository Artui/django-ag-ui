from __future__ import annotations

from django.http import HttpRequest
from django_spec_agents.persistence.utils import owner_id_for, resolve_owner_id


def saved_owner(request: HttpRequest) -> str | None:
    """The owner a stored thread is stamped with: the user, or a visitor's session."""
    owner_id = owner_id_for(request)
    if owner_id is not None:
        return owner_id
    if getattr(getattr(request, "session", None), "session_key", None) is None:
        return None
    return resolve_owner_id(request, allow_anonymous=True)


__all__ = ["saved_owner"]
