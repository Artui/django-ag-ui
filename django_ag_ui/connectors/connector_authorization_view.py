from __future__ import annotations

import json
import logging
from typing import Any, cast

from asgiref.sync import markcoroutinefunction, sync_to_async
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    HttpResponseRedirect,
    JsonResponse,
)
from django.http.response import HttpResponseBase
from django_spec_agents.connectors import credential_user
from django_spec_agents.utils import (
    AuthorizePredicate,
    GetUser,
    aauthorize,
    auth_error_response,
    sync_answer,
)

from django_ag_ui.agent.describe_error import describe_error
from django_ag_ui.connectors.types.connector_mount import ConnectorMount
from django_ag_ui.connectors.utils import (
    ConnectorRequestError,
    credential_is_shared,
    find,
    refuse_if_unavailable,
)

_logger = logging.getLogger("django_ag_ui.connectors")

CONNECTOR_AUTHORIZED_MESSAGE = "ag_ui.connector_authorized"
"""``type`` of the message the callback page posts, with ``id`` and ``ok``, to its opener and on
the ``BroadcastChannel`` of this same name."""

_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title></head>
<body><p>{title}. You can close this window.</p>
<script>
const message = {message};
if (window.BroadcastChannel) {{ new BroadcastChannel({channel}).postMessage(message); }}
if (window.opener) {{ window.opener.postMessage(message, {origin}); }}
window.close();
</script></body></html>
"""


class ConnectorAuthorizationView:
    """``connectors/<id>/authorize/`` (``DELETE`` signs out) and ``connectors/<id>/callback/``,
    over the mount's `AuthorizationFlow`, for any connector the caller sees.

    The credential is the caller's, or the connector's own under ``user=None`` when its
    ``credential_holder()`` is ``SHARED``, which only a caller ``can_write`` admits may set or
    clear (else ``403``). See the [Connectors](connectors.md) page for each step's wire.
    """

    def __init__(
        self,
        mount: ConnectorMount,
        *,
        callback: bool,
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        self._mount = mount
        self._callback = callback
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = csrf_exempt is True
        markcoroutinefunction(cast("Any", self))

    async def __call__(self, request: HttpRequest, connector_id: str) -> HttpResponseBase:
        response = await self._answer(request, connector_id)
        # `same-origin`, which SecurityMiddleware sets where no value is, cuts a popup's opener.
        response.headers["Cross-Origin-Opener-Policy"] = "unsafe-none"
        return response

    async def _answer(self, request: HttpRequest, connector_id: str) -> HttpResponseBase:
        deny = await aauthorize(
            request,
            get_user=self._get_user,
            require_authenticated=self._require_authenticated,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        allowed = ["GET"] if self._callback else ["GET", "POST", "DELETE"]
        if request.method not in allowed:
            return HttpResponseNotAllowed(allowed)
        try:
            connector = await self._visible(request, connector_id)
            # Signing out stays open, and the callback ends a sign-in already begun.
            if not self._callback and request.method != "DELETE":
                refuse = sync_to_async(refuse_if_unavailable, thread_sensitive=True)
                await refuse(self._mount.policy, request, connector)
        except ConnectorRequestError as error:
            return JsonResponse(error.body(), status=error.status)
        if self._callback:
            return await self._complete_page(request, connector)
        if request.method == "POST":
            await self._save(request, connector)
            return JsonResponse({"id": str(connector.pk), "authorized": True})
        if request.method == "DELETE":
            await self._mount.store.revoke(connector, credential_user(connector, request.user))
            return HttpResponse(status=204)
        redirect = await self._mount.flow.begin(request, connector)
        if redirect is None:
            body = {"error": "This connector takes its credential in a form: POST it here."}
            return JsonResponse(body, status=400)
        return HttpResponseRedirect(redirect)

    async def _visible(self, request: HttpRequest, connector_id: str) -> Any:
        return await sync_to_async(_connector, thread_sensitive=True)(
            self._mount, request, connector_id
        )

    async def _save(self, request: HttpRequest, connector: Any) -> None:
        credential = await self._mount.flow.complete(request, connector)
        await self._mount.store.save(
            connector, credential_user(connector, request.user), credential
        )

    async def _complete_page(self, request: HttpRequest, connector: Any) -> HttpResponse:
        try:
            await self._save(request, connector)
        except Exception as error:
            failed = describe_error(error)
            _logger.error("Connector %s callback failed: %s.", connector.pk, failed)
            return _page(request, self._mount, connector, ok=False)
        return _page(request, self._mount, connector, ok=True)


def _connector(mount: ConnectorMount, request: HttpRequest, connector_id: str) -> Any:
    """The visible connector, or a ``403`` on a shared credential ``can_write`` refuses."""
    connector = find(list(mount.policy.visible(request)), connector_id)
    shared = credential_is_shared(connector)
    if shared and not sync_answer(mount.policy.can_write(request, connector)):
        raise ConnectorRequestError("Only an editor connects a shared credential.", status=403)
    return connector


def _page(request: HttpRequest, mount: ConnectorMount, connector: Any, *, ok: bool) -> HttpResponse:
    """The callback's page: it tells its own origin and an opener on the mount's how it went."""
    origin = mount.callback_origin or f"{request.scheme}://{request.get_host()}"
    message = {"type": CONNECTOR_AUTHORIZED_MESSAGE, "id": str(connector.pk), "ok": ok}
    page = _PAGE.format(
        title="Connected" if ok else "Not connected",
        message=_script_json(message),
        origin=_script_json(origin),
        channel=_script_json(CONNECTOR_AUTHORIZED_MESSAGE),
    )
    return HttpResponse(page, status=200 if ok else 400)


def _script_json(value: Any) -> str:
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


__all__ = ["CONNECTOR_AUTHORIZED_MESSAGE", "ConnectorAuthorizationView"]
