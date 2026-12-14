from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, cast

from asgiref.sync import markcoroutinefunction, sync_to_async
from django.db.models import prefetch_related_objects
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize, auth_error_response
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError

from django_ag_ui.agent.types.widget_tools import WidgetTools
from django_ag_ui.reject_async_throttle import reject_async_throttle
from django_ag_ui.widgets.types.widget_mount import WidgetMount
from django_ag_ui.widgets.utils import (
    offered_modes,
    refresh_seconds,
    shown_operations,
    widget_paths,
    widget_row,
)
from django_ag_ui.widgets.widget_refresher import WidgetRefresher
from django_ag_ui.widgets.widget_request_error import WidgetRequestError
from django_ag_ui.widgets.widget_saver import WidgetSaver

_REQUEST_KEYS = frozenset({"title", "scope", "mode"})


class WidgetsView:
    """The saved widgets of one mount, over the widget model's ``WidgetPolicy``.

    Mounted by [`AGUIServer`][django_ag_ui.AGUIServer] with ``widgets=`` at ``widgets/`` and
    below. It finds a widget only among those the policy's ``visible`` returns, and saves or
    deletes only what its ``can_write`` admits:

    - ``GET    widgets/``               the caller's widgets and the modes they may save;
    - ``POST   widgets/``               save a surface the agent drew in the caller's thread;
    - ``GET    widgets/<id>/``          the operations that draw it, as this viewer may see them;
    - ``DELETE widgets/<id>/``          delete it;
    - ``POST   widgets/<id>/refresh/``  read its bound data again, as this viewer;
    - ``PUT`` and ``DELETE`` on ``widgets/<id>/pin/``  this viewer's own pin.

    Every route needs a signed-in user, whatever the mount's ``require_authenticated`` says: a
    pin, a floor and a refreshed value each belong to one. CSRF is the editors': an unstated
    ``csrf_exempt`` is ``False``, and a ``POST`` must be ``application/json`` (else ``415``).
    The bodies are on the [Saved widgets](widgets.md) page.
    """

    def __init__(
        self,
        mount: WidgetMount,
        *,
        namespace: str,
        step_store: Callable[[HttpRequest], Any],
        tools: Callable[[HttpRequest], WidgetTools],
        model: Callable[[HttpRequest], Any],
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        policy = mount.model.widget_policy()
        assert policy is not None
        reject_async_throttle(mount.throttle, allows="live save")
        self._mount = mount
        self._policy: Any = policy
        # Off the event loop, since a ``deps_factory`` may read the database.
        in_thread = sync_to_async(tools, thread_sensitive=True)
        self._saver = WidgetSaver(
            mount, policy, step_store=step_store, tools=in_thread, model=model
        )
        self._refresher = WidgetRefresher(mount, namespace=namespace, tools=in_thread)
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = csrf_exempt is True
        markcoroutinefunction(cast("Any", self))

    async def __call__(
        self, request: HttpRequest, widget_id: str | None = None, action: str | None = None
    ) -> HttpResponseBase:
        deny = await aauthorize(
            request,
            get_user=self._get_user,
            require_authenticated=True,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        try:
            if widget_id is None:
                return await self._collection(request)
            return await self._item(request, widget_id, action)
        except WidgetRequestError as error:
            return _refused(error)
        except InvalidWidgetError as error:
            field = error.field if error.field in _REQUEST_KEYS else None
            return _refused(WidgetRequestError(400, str(error), field=field))
        except WidgetWriteRefusedError as error:
            return _refused(WidgetRequestError(403, str(error)))

    async def _collection(self, request: HttpRequest) -> HttpResponseBase:
        if request.method == "GET":
            return JsonResponse(await sync_to_async(self._list, thread_sensitive=True)(request))
        if request.method != "POST":
            return HttpResponseNotAllowed(["GET", "POST"])
        widget = await self._saver.save(request, _body(request))
        row = await sync_to_async(widget_row, thread_sensitive=True)(widget)
        return JsonResponse(row | {"paths": widget_paths(widget)}, status=201)

    async def _item(
        self, request: HttpRequest, widget_id: str, action: str | None
    ) -> HttpResponseBase:
        allowed = {"pin": ["PUT", "DELETE"], "refresh": ["POST"], None: ["GET", "DELETE"]}[action]
        if request.method not in allowed:
            return HttpResponseNotAllowed(allowed)
        widget = await sync_to_async(self._find, thread_sensitive=True)(request, widget_id)
        if action == "refresh":
            return JsonResponse(await self._refresh(request, widget))
        if request.method == "GET":
            shown = await self._refresher.last_shown(request, widget)
            detail = sync_to_async(self._detail, thread_sensitive=True)
            return JsonResponse(await detail(request, widget, shown))
        change = self._delete if action is None else self._pin
        await sync_to_async(change, thread_sensitive=True)(request, widget)
        return HttpResponse(status=204)

    async def _refresh(self, request: HttpRequest, widget: AbstractWidget) -> dict[str, Any]:
        body = _body(request)
        if widget.mode == WidgetMode.SNAPSHOT:
            raise WidgetRequestError(409, "a snapshot is never refreshed")
        seconds = await sync_to_async(refresh_seconds, thread_sensitive=True)(
            self._policy, request, widget
        )
        if "clientResults" not in body:
            return await self._refresher.first_leg(request, widget, seconds)
        results = body["clientResults"]
        if not isinstance(results, dict):
            raise WidgetRequestError(400, "clientResults must be an object", field="clientResults")
        return await self._refresher.second_leg(request, widget, seconds, results)

    def _list(self, request: HttpRequest) -> dict[str, Any]:
        widgets = list(self._policy.visible(request))
        pinned = self._pinned(request)
        scope = request.GET.get("scope")
        if scope in list(WidgetScope):
            widgets = [widget for widget in widgets if widget.scope == scope]
        if request.GET.get("pinned") == "1":
            widgets = [widget for widget in widgets if widget.pk in pinned]
        prefetch_related_objects(
            [widget for widget in widgets if widget.mode == WidgetMode.SNAPSHOT], "saved_by"
        )
        widgets.sort(key=lambda widget: (widget.created_at, widget.pk), reverse=True)
        rows = [
            widget_row(widget)
            | {
                "pinned": widget.pk in pinned,
                "createdAt": widget.created_at.isoformat(),
                "updatedAt": widget.saved_at.isoformat(),
            }
            for widget in widgets
        ]
        return {"widgets": rows, "modes": offered_modes(self._policy, request)}

    def _find(self, request: HttpRequest, widget_id: str) -> AbstractWidget:
        for widget in self._policy.visible(request):
            if str(widget.pk) == widget_id:
                return widget
        raise WidgetRequestError(404, "not found")

    def _detail(self, request: HttpRequest, widget: AbstractWidget, shown: Any) -> dict[str, Any]:
        return widget_row(widget) | {
            "pinned": widget.pk in self._pinned(request),
            "catalogId": widget.catalog_id,
            "operations": shown_operations(request, widget, shown),
            "paths": widget_paths(widget),
            "minRefreshSeconds": refresh_seconds(self._policy, request, widget),
        }

    def _delete(self, request: HttpRequest, widget: AbstractWidget) -> None:
        if not self._policy.can_write(request, widget):
            raise WidgetRequestError(403, "this caller may not delete the widget")
        widget.delete()

    def _pin(self, request: HttpRequest, widget: AbstractWidget) -> None:
        pin: dict[str, Any] = {"user_id": request.user.pk, "widget_id": widget.pk}
        if request.method == "PUT":
            self._mount.pins._default_manager.get_or_create(**pin)
        else:
            self._mount.pins._default_manager.filter(**pin).delete()

    def _pinned(self, request: HttpRequest) -> set[Any]:
        pins = self._mount.pins._default_manager.filter(user_id=request.user.pk)
        return set(pins.values_list("widget_id", flat=True))


def _refused(error: WidgetRequestError) -> JsonResponse:
    body = {"error": str(error)} | ({} if error.field is None else {"field": error.field})
    response = JsonResponse(body, status=error.status)
    if error.retry_after is not None:
        response["Retry-After"] = str(error.retry_after)
    return response


def _body(request: HttpRequest) -> dict[str, Any]:
    if request.content_type != "application/json":
        raise WidgetRequestError(415, "a write must be application/json")
    try:
        body = json.loads(request.body)
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise WidgetRequestError(400, "the request body must be a JSON object")
    return body


__all__ = ["WidgetsView"]
