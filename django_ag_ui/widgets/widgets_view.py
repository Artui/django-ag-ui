from __future__ import annotations

import contextlib
import json
import math
from collections.abc import Callable
from typing import Any, cast

from asgiref.sync import markcoroutinefunction, sync_to_async
from django.db import NotSupportedError, router, transaction
from django.db.models import QuerySet, prefetch_related_objects
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.utils import (
    AuthorizePredicate,
    GetUser,
    aauthorize,
    auth_error_response,
    sync_answer,
)
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.actions.run_widget_action import run_widget_action
from django_spec_agents.widgets.actions.types.action_status import ActionStatus
from django_spec_agents.widgets.actions.utils import dump_binding
from django_spec_agents.widgets.change_widget_scope import change_widget_scope
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.recipe.same_value import same_value
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError

from django_ag_ui.agent.types.widget_tools import WidgetTools
from django_ag_ui.reject_async_throttle import reject_async_throttle
from django_ag_ui.skills.managed_entry import managed_entry
from django_ag_ui.widgets.types.widget_mount import WidgetMount
from django_ag_ui.widgets.utils import (
    offered_modes,
    refresh_seconds,
    row_rights,
    shown_operations,
    widget_actions,
    widget_paths,
    widget_row,
)
from django_ag_ui.widgets.widget_reader import WidgetReader
from django_ag_ui.widgets.widget_refresher import WidgetRefresher
from django_ag_ui.widgets.widget_request_error import WidgetRequestError
from django_ag_ui.widgets.widget_saver import WidgetSaver
from django_ag_ui.widgets.widget_updater import WidgetUpdater

_REQUEST_KEYS = frozenset({"title", "scope", "mode"})


class WidgetsView:
    """The saved widgets of one mount, over the widget model's ``WidgetPolicy``.

    Mounted by [`AGUIServer`][django_ag_ui.AGUIServer] with ``widgets=`` at ``widgets/`` and
    below. It finds a widget only among those the policy's ``visible`` returns, and saves, moves or
    deletes only what its ``can_write`` admits:

    - ``GET    widgets/``               the caller's widgets and the modes they may save;
    - ``POST   widgets/``               save a surface the agent drew in the caller's thread, once
      for each ``saveKey``;
    - ``GET    widgets/<id>/``          the operations that draw it, as this viewer may see them;
    - ``PATCH  widgets/<id>/``          share it, or take it back as personal;
    - ``DELETE widgets/<id>/``          delete it;
    - ``POST   widgets/<id>/refresh/``  read its bound data again, as this viewer;
    - ``POST   widgets/<id>/actions/``  take a click on it: ask this viewer, unless the mount's
      ``one_click`` names it, then call the tool;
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
        files: Any = None,
    ) -> None:
        policy = mount.model.widget_policy()
        assert policy is not None
        reject_async_throttle(mount.throttle, allows="live save")
        self._mount = mount
        self._policy: Any = policy
        # Off the event loop, since a ``deps_factory`` may read the database.
        in_thread = sync_to_async(tools, thread_sensitive=True)
        self._tools = in_thread
        self._saver = WidgetSaver(
            mount,
            policy,
            step_store=step_store,
            tools=in_thread,
            model=model,
            find=self._find,
            files=files,
        )
        self._release = getattr(files, "release_widget", None)
        self._refresher = WidgetRefresher(mount, namespace=namespace, tools=in_thread)
        self._reader = WidgetReader(
            policy,
            refresher=self._refresher,
            find=self._find,
            detail=self._detail,
            updater=WidgetUpdater(
                policy,
                saver=self._saver,
                refresher=self._refresher,
                step_store=step_store,
                find=self._find,
                files=files,
            ),
        )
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
            return _refused(WidgetRequestError(400, str(error), field=field, reason=error.code))
        except WidgetWriteRefusedError as error:
            return _refused(WidgetRequestError(403, str(error)))

    def _toolset(
        self, request: HttpRequest, run_input: Any, message_history: Any, updates: bool
    ) -> Any:
        """The tools of a run about a widget, ``update_widget`` with ``updates``, else ``None``."""
        return self._reader.toolset(request, run_input, message_history, updates)

    async def _collection(self, request: HttpRequest) -> HttpResponseBase:
        if request.method == "GET":
            return JsonResponse(await sync_to_async(self._list, thread_sensitive=True)(request))
        if request.method != "POST":
            return HttpResponseNotAllowed(["GET", "POST"])
        widget, is_new = await self._saver.save(request, _body(request))
        return JsonResponse(await _kept(widget), status=201 if is_new else 200)

    async def _item(
        self, request: HttpRequest, widget_id: str, action: str | None
    ) -> HttpResponseBase:
        allowed = {"pin": ["PUT", "DELETE"], None: ["GET", "PATCH", "DELETE"]}.get(action, ["POST"])
        if request.method not in allowed:
            return HttpResponseNotAllowed(allowed)
        widget = await sync_to_async(self._find, thread_sensitive=True)(request, widget_id)
        if action == "refresh":
            return JsonResponse(await self._refresh(request, widget))
        if action == "actions":
            return JsonResponse(await self._act(request, widget))
        if request.method == "GET":
            shown = await self._refresher.last_shown(request, widget)
            fetched = sync_to_async(self._fetched, thread_sensitive=True)
            return JsonResponse(await fetched(request, widget, shown))
        if request.method == "PATCH":
            return JsonResponse(await _kept(await self._move(request, widget)))
        change = self._delete if action is None else self._pin
        await sync_to_async(change, thread_sensitive=True)(request, widget)
        return HttpResponse(status=204)

    async def _move(self, request: HttpRequest, widget: AbstractWidget) -> AbstractWidget:
        """The widget in the scope the body asks for; whatever stops the move is the scope's."""
        scope = _body(request).get("scope")
        if scope not in list(WidgetScope):
            raise WidgetRequestError(400, "scope must be personal or shared", field="scope")
        tools = await self._tools(request)
        _on_the_write_alias(widget)
        try:
            return await change_widget_scope(
                self._policy,
                request,
                widget,
                WidgetScope(scope),
                toolsets=tools.toolsets,
                deps=tools.deps,
                capabilities=tools.capabilities,
            )
        except InvalidWidgetError as error:
            raise WidgetRequestError(400, str(error), field="scope", reason=error.code) from error
        except type(widget).DoesNotExist as error:
            raise WidgetRequestError(404, "not found") from error

    async def _refresh(self, request: HttpRequest, widget: AbstractWidget) -> dict[str, Any]:
        body = _body(request)
        if widget.mode == WidgetMode.SNAPSHOT:
            raise WidgetRequestError(409, "a snapshot is never refreshed")
        seconds = await sync_to_async(refresh_seconds, thread_sensitive=True)(
            self._policy, request, widget
        )
        if "clientResults" not in body:
            answer = await self._refresher.first_leg(request, widget, seconds)
            return answer | {"version": widget.version}
        results = body["clientResults"]
        if not isinstance(results, dict):
            raise WidgetRequestError(400, "clientResults must be an object", field="clientResults")
        answer = await self._refresher.second_leg(request, widget, seconds, results)
        return answer | {"version": widget.version}

    async def _act(self, request: HttpRequest, widget: AbstractWidget) -> dict[str, Any]:
        """Only the name, the context and the consent are read: the binding says what to call."""
        body = _body(request)
        if widget.mode == WidgetMode.SNAPSHOT:
            raise WidgetRequestError(409, "a snapshot takes no actions")
        name, context, consent = (body.get(key) for key in ("name", "context", "consent"))
        if not isinstance(name, str):
            raise WidgetRequestError(400, "name must be a string", field="name")
        if not isinstance(context, dict):
            raise WidgetRequestError(400, "context must be an object", field="context")
        if not isinstance(consent, str | None):
            raise WidgetRequestError(400, "consent must be a string", field="consent")
        tools = await self._tools(request)
        result = await run_widget_action(
            widget,
            name,
            context,
            toolsets=tools.toolsets,
            capabilities=tools.capabilities,
            deps=tools.deps,
            audit_logger=tools.audit_logger,
            consent=consent,
            one_click=self._runs_on_click(widget, name),
            prompts=tools.prompts,
        )
        if result.status is ActionStatus.OK:
            await self._refresher.let_one_through(request, widget)
        answer: dict[str, Any] = {"status": str(result.status)}
        if (card := result.consent) is None:
            return answer
        asked: dict[str, Any] = {
            "token": card.token,
            "tool": card.tool,
            "arguments": card.arguments,
        }
        if card.prompt is not None:
            asked["prompt"] = card.prompt
        return answer | {"consent": asked}

    def _runs_on_click(self, widget: AbstractWidget, name: str) -> bool:
        """`test_every_other_button_...` needs the name, `..._another_binding_...` the rest."""
        return name in self._mount.one_click and same_value(
            widget.actions.get(name), dump_binding(self._mount.actions[name])
        )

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
            | row_rights(self._policy, request, widget)
            | managed_entry(self._policy, request, widget)
            for widget in widgets
        ]
        return {"widgets": rows, "modes": offered_modes(self._policy, request)}

    def _find(self, request: HttpRequest, widget_id: str) -> AbstractWidget:
        visible = self._policy.visible(request)
        if isinstance(visible, QuerySet):
            shown = {str(pk): pk for pk in visible.values_list("pk", flat=True)}
            if widget_id not in shown:
                raise WidgetRequestError(404, "not found")
            # A sliced or combined queryset takes no filter, and a window may lose the row: walk it.
            with contextlib.suppress(TypeError, NotSupportedError):
                visible = list(visible.filter(pk=shown[widget_id])) or visible
        for widget in visible:
            if str(widget.pk) == widget_id:
                return widget
        raise WidgetRequestError(404, "not found")

    def _fetched(self, request: HttpRequest, widget: AbstractWidget, shown: Any) -> dict[str, Any]:
        detail = self._detail(request, widget, shown)
        return detail | managed_entry(self._policy, request, widget)

    def _detail(self, request: HttpRequest, widget: AbstractWidget, shown: Any) -> dict[str, Any]:
        return widget_row(widget) | {
            "pinned": widget.pk in self._pinned(request),
            "catalogId": widget.catalog_id,
            "operations": shown_operations(request, widget, shown),
            "paths": widget_paths(widget),
            "actions": widget_actions(widget),
            "minRefreshSeconds": refresh_seconds(self._policy, request, widget),
            "version": widget.version,
        }

    def _delete(self, request: HttpRequest, widget: AbstractWidget) -> None:
        if not sync_answer(self._policy.can_write(request, widget)):
            raise WidgetRequestError(403, "this caller may not delete the widget")
        with transaction.atomic(using=router.db_for_write(type(widget))):
            if self._release is not None:
                self._release(widget)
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


async def _kept(widget: AbstractWidget) -> dict[str, Any]:
    """The answer to a save and to a move."""
    row = await sync_to_async(widget_row, thread_sensitive=True)(widget)
    return row | {"paths": widget_paths(widget), "actions": widget_actions(widget)}


def _refused(error: WidgetRequestError) -> JsonResponse:
    said = {"field": error.field, "reason": error.reason}
    body = {"error": str(error)} | {key: text for key, text in said.items() if text is not None}
    response = JsonResponse(body, status=error.status)
    if error.retry_after is not None:
        response["Retry-After"] = str(error.retry_after)
    return response


def _on_the_write_alias(widget: AbstractWidget) -> None:
    """Point ``widget`` at its write alias: a scope change locks its row, and a replica cannot."""
    widget._state.db = router.db_for_write(type(widget), instance=widget)


def _body(request: HttpRequest) -> dict[str, Any]:
    if request.content_type != "application/json":
        raise WidgetRequestError(415, "a write must be application/json")
    try:
        body = json.loads(request.body, parse_float=_finite, parse_constant=_finite)
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise WidgetRequestError(400, "the request body must be a JSON object")
    return body


def _finite(text: str) -> float:
    """A number the answer can repeat: JSON has no NaN and no infinity, though Python reads them."""
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(text)
    return number


__all__ = ["WidgetsView"]
