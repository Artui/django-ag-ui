from __future__ import annotations

import copy
from io import BytesIO
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.core.handlers.asgi import ASGIRequest
from django.core.handlers.wsgi import WSGIRequest
from django.http import HttpRequest
from django_spec_agents.agent.types.agent_deps import AgentDeps

_TOOL_REQUEST = "_ag_ui_shared_tool_request"
_WSGI_KEPT = ("SERVER_NAME", "SERVER_PORT", "PATH_INFO")
_ASGI_KEPT = ("type", "asgi", "http_version", "server", "path", "root_path", "method")


class SharedOwner:
    """The principal a shared run's stores see: authenticated, its pk the sentinel, no perms."""

    is_authenticated = True
    is_anonymous = False
    is_active = True
    is_staff = False
    is_superuser = False

    def __init__(self, pk: str) -> None:
        self.pk = pk

    def has_perm(self, perm: str, obj: Any = None) -> bool:
        return False

    def has_perms(self, perm_list: Any, obj: Any = None) -> bool:
        return False

    def has_module_perms(self, app_label: str) -> bool:
        return False

    def __str__(self) -> str:
        return self.pk


def sentinel(mount_id: str, service_user: Any = None) -> str:
    """The owner id of a mount's shared rows; a ``:`` in the mount id would collide."""
    if ":" in mount_id:
        raise ImproperlyConfigured(f"a shared mount id may not contain ':', got {mount_id!r}")
    if service_user is None:
        return f"shared:{mount_id}"
    return f"shared:{mount_id}:{service_user.pk}"


def shared_requests(
    request: HttpRequest, owner: str, tool_user: Any
) -> tuple[HttpRequest, HttpRequest]:
    """The run request (as ``SharedOwner``, marked) and the tool-facing request, reader intact."""
    tool_request = _tool_facing(request, tool_user)
    run_request = copy.copy(request)
    _bind_user(run_request, SharedOwner(owner))
    setattr(run_request, _TOOL_REQUEST, tool_request)
    return run_request, tool_request


def tool_request_for(request: HttpRequest) -> HttpRequest | None:
    """The tool-facing request a shared run request carries, ``None`` on any other request."""
    return getattr(request, _TOOL_REQUEST, None)


def shared_deps(tool_request: HttpRequest) -> AgentDeps:
    """A shared run's deps, built from the tool-facing request only."""
    return AgentDeps(
        user=tool_request.user,
        ip_address=None,
        call_context={"request": tool_request},
    )


def _tool_facing(request: HttpRequest, tool_user: Any) -> HttpRequest:
    if isinstance(request, ASGIRequest):
        scope = {key: request.scope[key] for key in _ASGI_KEPT if key in request.scope}
        scope["headers"] = [(b"host", request.get_host().encode("latin1"))]
        scope["scheme"] = request.scheme
        built: HttpRequest = ASGIRequest(scope, BytesIO())
    else:
        environ = {key: request.META[key] for key in _WSGI_KEPT if key in request.META}
        environ["HTTP_HOST"] = request.get_host()
        environ["REQUEST_METHOD"] = request.method or "GET"
        environ["wsgi.input"] = BytesIO()
        environ["wsgi.url_scheme"] = request.scheme
        built = WSGIRequest(environ)
    _bind_user(built, tool_user)
    return built


def _bind_user(request: HttpRequest, user: Any) -> None:
    async def auser() -> Any:
        return user

    request.user = user
    request.auser = auser


__all__ = ["SharedOwner", "sentinel", "shared_deps", "shared_requests", "tool_request_for"]
