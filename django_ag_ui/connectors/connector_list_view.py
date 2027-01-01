from __future__ import annotations

import logging
from typing import Any, cast

from asgiref.sync import markcoroutinefunction, sync_to_async
from django.http import HttpRequest, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.connectors import connector_unavailable_reason, credential_user
from django_spec_agents.utils import (
    AuthorizePredicate,
    GetUser,
    aauthorize,
    auth_error_response,
    sync_answer,
)

from django_ag_ui.agent.describe_error import describe_error
from django_ag_ui.connectors.types.connector_mount import ConnectorMount
from django_ag_ui.connectors.utils import available_entry

_logger = logging.getLogger("django_ag_ui.connectors")


class ConnectorListView:
    """``GET connectors/available/``: every connector the caller sees, disabled ones too, each
    marked ``editable`` by the policy's ``can_write``, with the caller's own sign-in state.

    Mounted with ``connectors=`` alone, as ``authorize/`` is. A row the caller cannot edit
    carries no URL. The wire is on the [Connectors](connectors.md) page.
    """

    def __init__(
        self,
        mount: ConnectorMount,
        *,
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        self._mount = mount
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = csrf_exempt is True
        markcoroutinefunction(cast("Any", self))

    async def __call__(self, request: HttpRequest) -> HttpResponseBase:
        deny = await aauthorize(
            request,
            get_user=self._get_user,
            require_authenticated=self._require_authenticated,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        if request.method != "GET":
            return HttpResponseNotAllowed(["GET"])
        rows = await sync_to_async(self._rows, thread_sensitive=True)(request)
        listed = []
        for connector, editable, reason in rows:
            user = credential_user(connector, request.user)
            try:
                authorized = await self._mount.store.get(connector, user) is not None
            except Exception as error:
                message = "The credential of connector %s could not be read: %s."
                _logger.error(message, connector.pk, describe_error(error))
                authorized = False
            entry = available_entry(
                connector, editable=editable, authorized=authorized, unavailable_reason=reason
            )
            listed.append(entry)
        return JsonResponse({"connectors": listed})

    def _rows(self, request: HttpRequest) -> list[tuple[Any, bool, str | None]]:
        policy = self._mount.policy
        return [
            (
                row,
                sync_answer(policy.can_write(request, row)),
                connector_unavailable_reason(policy, request, row),
            )
            for row in policy.visible(request)
        ]


__all__ = ["ConnectorListView"]
