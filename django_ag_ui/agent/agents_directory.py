from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from django.apps import apps
from django.core.checks import CheckMessage
from django.core.checks import Warning as CheckWarning
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, HttpResponseNotAllowed
from django.http.response import HttpResponseBase
from django.urls import URLPattern, path, reverse
from django_spec_agents.utils import auth_error_response

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.ag_ui_config import AGUIConfig
from django_ag_ui.persistence.fresh_list_response import fresh_list_response

DEFAULT_DIRECTORY_NAMESPACE = "ag_ui_agents"
UNSCOPED_STORES_CHECK_ID = "django_ag_ui.W001"

# Route name to entry key, keyed as django-admin-agent's sidebar context keys them.
_URL_KEYS = (
    ("endpoint", "endpoint"),
    ("tools", "tools_url"),
    ("threads", "threads_url"),
    ("runs", "runs_url"),
    ("skills", "skills_url"),
    ("skill_editor", "skill_editor_url"),
    ("routines", "routines_url"),
    ("attachments", "attachments_url"),
    ("transcribe", "transcribe_url"),
    ("capabilities", "capabilities_url"),
    ("widgets", "widgets_url"),
    ("mentions", "mentions_url"),
)


class AgentsDirectory:
    """One view over several [`AGUIServer`][django_ag_ui.AGUIServer] mounts, mounted once.

    ```python
    home = AgentsDirectory([spa_agent, admin_agent])
    urlpatterns = [path("agents-home/", home.urls), ...]
    ```

    - ``GET agents/`` (name ``agents``): ``{"agents": [...]}``, one entry per mount the
      caller may use, in list order: ``id``, ``name``, ``description`` and one URL per
      list-level route (``endpoint``, ``tools_url``, ``threads_url``, ``runs_url``,
      ``skills_url``, ``skill_editor_url``, ``routines_url``, ``attachments_url``,
      ``transcribe_url``, ``capabilities_url``, ``connectors_url``, ``widgets_url``,
      ``mentions_url``), ``None`` for a route that mount does not serve, and
      ``capabilities``, the mount's
      [`agent_capabilities()`][django_ag_ui.AGUIServer.agent_capabilities] under AG-UI's
      wire keys. ETag and ``304`` as on ``threads/``; no stream.
    - ``GET inbox/`` (name ``inbox``): ``{"threads": [...]}``, every admitted mount's own
      ``threads/`` rows, each with ``agent_id``, merged newest first by ``updated_at``
      (``None`` last, ties in list order). ``?limit`` caps each mount's share, clamped to
      that mount's ``thread_list_limit``; nothing is cut across mounts. ETag polling and,
      over ASGI with ``Accept: text/event-stream``, SSE exactly as ``threads/``.

    Which mounts a caller sees is each mount's own policy
    ([`AGUIServer.admits`][django_ag_ui.AGUIServer.admits]), run on its own copy of the
    request, so a token mount and a session mount each list under their own principal. A
    mount that denies is left out of both routes; when none admits, the answer is ``401``,
    or ``403`` when every denial was ``403``.

    Every server needs ``id=`` and its own ``namespace``, mounted at the top of the
    urlconf so ``reverse(f"{namespace}:endpoint")`` resolves. ``config`` supplies the
    stream's ``heartbeat_seconds``. One stream tick lists each admitted mount's threads
    (and reads its run store), every two seconds, per open stream.
    """

    def __init__(
        self,
        servers: Sequence[AGUIServer],
        *,
        namespace: str = DEFAULT_DIRECTORY_NAMESPACE,
        config: AGUIConfig | None = None,
    ) -> None:
        if not servers:
            raise ImproperlyConfigured("AgentsDirectory needs at least one AGUIServer")
        ids: set[str] = set()
        namespaces: set[str] = set()
        for server in servers:
            if server.id is None:
                raise ImproperlyConfigured("AgentsDirectory needs id= on every AGUIServer")
            if server.id in ids:
                raise ImproperlyConfigured(f"AgentsDirectory: id {server.id!r} is repeated")
            if server.namespace in namespaces:
                raise ImproperlyConfigured(
                    f"AgentsDirectory: namespace {server.namespace!r} is repeated"
                )
            ids.add(server.id)
            namespaces.add(server.namespace)
        self._servers = tuple(servers)
        self._namespace = namespace
        self._config = config if config is not None else build_ag_ui_config()

    @property
    def urls(self) -> tuple[list[URLPattern], str, str]:
        """The namespaced ``(patterns, app_name, namespace)`` triple ``path()`` mounts."""
        inbox = path("inbox/", self._inbox, name="inbox")
        patterns = [
            path("agents/", self._agents, name="agents"),
            _CheckedPattern(inbox, self._unscoped_store_warnings),
        ]
        return patterns, self._namespace, self._namespace

    def _unscoped_store_warnings(self) -> list[CheckMessage]:
        shared = [s.id for s in self._servers if _unscoped_default(s.conversation_store)]
        if len(shared) < 2:
            return []
        names = ", ".join(repr(agent_id) for agent_id in shared)
        return [
            CheckWarning(
                f"AgentsDirectory {self._namespace!r}: mounts {names} share the unscoped "
                "DefaultConversationStore partition, so a user both admit sees each thread "
                "under every one of them.",
                hint="Give each mount DefaultConversationStore(scope=<its id>), or silence "
                f"{UNSCOPED_STORES_CHECK_ID} when the mounts never admit the same user.",
                id=UNSCOPED_STORES_CHECK_ID,
            )
        ]

    async def _agents(self, request: HttpRequest) -> HttpResponseBase:
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        admitted: list[AGUIServer] = []
        denials: list[int] = []
        for server in self._servers:
            deny = await server.admits(request)
            if deny is None:
                admitted.append(server)
            else:
                denials.append(deny)
        if not admitted:
            return auth_error_response(_deny_status(denials))
        body = {"agents": [_entry(server) for server in admitted]}

        async def current() -> dict[str, Any]:
            return body

        return await fresh_list_response(request, current, heartbeat_seconds=0, stream=False)

    async def _inbox(self, request: HttpRequest) -> HttpResponseBase:
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        limit = _requested_limit(request)
        first = await self._merged(request, limit)
        if isinstance(first, int):
            return auth_error_response(first)
        pending: list[dict[str, Any]] = [first]

        async def current() -> dict[str, Any]:
            if pending:
                return pending.pop()
            merged = await self._merged(request, limit)
            return {"threads": []} if isinstance(merged, int) else merged

        return await fresh_list_response(
            request, current, heartbeat_seconds=self._config.heartbeat_seconds
        )

    async def _merged(self, request: HttpRequest, limit: int | None) -> dict[str, Any] | int:
        """Every admitted mount's rows newest first, or the deny status when none admits."""
        rows: list[dict[str, Any]] = []
        denials: list[int] = []
        for server in self._servers:
            listed = await server.thread_rows(request, limit=limit)
            if isinstance(listed, int):
                denials.append(listed)
            else:
                rows.extend(listed)
        if len(denials) == len(self._servers):
            return _deny_status(denials)
        return {"threads": sorted(rows, key=_newest_first)}


class _CheckedPattern(URLPattern):
    """A route whose urls check also runs the directory's own; Django checks every pattern."""

    def __init__(self, route: URLPattern, extra: Callable[[], list[CheckMessage]]) -> None:
        super().__init__(route.pattern, route.callback, route.default_args, route.name)
        self._extra = extra

    def check(self) -> list[CheckMessage]:
        return [*super().check(), *self._extra()]


def _unscoped_default(store: object) -> bool:
    if not apps.is_installed("django_spec_agents.contrib.store"):
        return False
    # Imported late: the store's module defines models, which need the app installed.
    from django_spec_agents.contrib.store.default_conversation_store import (
        DefaultConversationStore,
    )

    return isinstance(store, DefaultConversationStore) and getattr(store, "_scope", None) is None


def _entry(server: AGUIServer) -> dict[str, Any]:
    """One ``agents/`` entry: the mount's identity, route URLs and declared capabilities."""
    mounted = set(server.routes())
    urls = {
        key: reverse(f"{server.namespace}:{name}") if name in mounted else None
        for name, key in _URL_KEYS
    }
    urls["connectors_url"] = _connectors_url(server, mounted)
    capabilities = server.agent_capabilities().model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    capabilities.pop("maxContextChars", None)
    identity = {
        "id": server.id,
        "name": server.name or server.id,
        "description": server.description or "",
    }
    return identity | urls | {"capabilities": capabilities}


def _connectors_url(server: AGUIServer, mounted: set[str]) -> str | None:
    """The editor's ``connectors/``, or the base of ``connectors/available/`` without an editor."""
    if "connectors" in mounted:
        return reverse(f"{server.namespace}:connectors")
    if "connectors_available" in mounted:
        return reverse(f"{server.namespace}:connectors_available").removesuffix("available/")
    return None


def _newest_first(row: dict[str, Any]) -> tuple[bool, float]:
    updated = row.get("updated_at")
    if updated is None:
        return True, 0.0
    return False, -datetime.fromisoformat(updated).timestamp()


def _deny_status(denials: list[int]) -> int:
    return 401 if 401 in denials else 403


def _requested_limit(request: HttpRequest) -> int | None:
    """``?limit`` when it is a positive integer, else ``None`` (each mount's own cap)."""
    try:
        requested = int(request.GET.get("limit", ""))
    except ValueError:
        return None
    return requested if requested >= 1 else None


__all__ = ["AgentsDirectory"]
