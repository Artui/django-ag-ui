from __future__ import annotations

import asyncio
import contextlib
import datetime
import hashlib
import json
import logging
import math
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from typing import Any
from uuid import uuid4

from django.core.cache import cache
from django.http import HttpRequest
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.recipe import (
    Recipe,
    RecipeCall,
    RecipePath,
    resolve_arguments,
)
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus

from django_ag_ui.agent.type_names import type_names
from django_ag_ui.agent.types.widget_tools import WidgetTools
from django_ag_ui.widgets.types.widget_mount import WidgetMount
from django_ag_ui.widgets.utils import readable_recipe
from django_ag_ui.widgets.widget_request_error import WidgetRequestError

_logger = logging.getLogger("django_ag_ui.widgets")
_SECOND_LEG_SECONDS = 300
# A path no leg can finish says so; `client` is only for one the browser's results complete.
_WORST_FIRST = (
    ReplayStatus.REFUSED,
    ReplayStatus.UNAVAILABLE,
    ReplayStatus.FAILED,
    ReplayStatus.CLIENT,
)


class WidgetRefresher:
    """Refreshes a live widget as the viewer, in one leg, or two when the browser holds a call.

    The wait, the values last shown and a waiting leg are in the cache, per mount and viewer."""

    def __init__(
        self,
        mount: WidgetMount,
        *,
        namespace: str,
        tools: Callable[[HttpRequest], Awaitable[WidgetTools]],
    ) -> None:
        self._mount = mount
        self._namespace = namespace
        self._tools = tools

    async def first_leg(
        self, request: HttpRequest, widget: AbstractWidget, interval: int
    ) -> dict[str, Any]:
        """Replay every server call, and answer with the calls the browser must make."""
        wait = await self._spend(request, widget, interval)
        async with self._given_back_on_a_crash(request, widget, wait):
            recipe = readable_recipe(widget)
            if recipe is None:
                _logger.warning("The recipe of widget %s cannot be read; save it again", widget.pk)
                return _answer({"": ReplayResult(ReplayStatus.UNAVAILABLE)})
            at = datetime.datetime.now(datetime.UTC)
            arguments = resolve_arguments(recipe, at=at)
            results: dict[str, Any] = {}
            statuses: dict[str, ReplayStatus] = {}
            tools = await self._tools(request)
            for call in recipe.calls:
                replayed = await replay_tool_call(
                    tools.toolsets,
                    ReplayCall(call.toolset, call.tool, arguments[call.id], call.side),
                    tools.deps,
                    capabilities=tools.capabilities,
                    mode=ReplayMode.REFRESH,
                    audit_logger=tools.audit_logger,
                    read_only_tools=self._mount.read_only_tools,
                    guard=tools.guard,
                )
                statuses[call.id] = self._allowed(call, replayed.status)
                if replayed.status is ReplayStatus.OK:
                    results[call.id] = replayed.value
            outcomes = await self._evaluate(widget, recipe, results, statuses, at)
            await self._keep_shown(request, widget, outcomes, interval)
            waiting = {
                call
                for pointer, path in recipe.paths.items()
                if outcomes[pointer].status is ReplayStatus.CLIENT
                for call in path.calls
                if statuses[call] is ReplayStatus.CLIENT
            }
            if not waiting:
                return _answer(outcomes)
            pending = {
                "at": at,
                "results": results,
                "statuses": statuses,
                "waiting": waiting,
                "wait": wait,
            }
            await cache.aset(self._key("pending", request, widget), pending, _SECOND_LEG_SECONDS)
            calls = [
                {"id": call.id, "tool": call.tool, "args": arguments[call.id]}
                for call in recipe.calls
                if call.id in waiting
            ]
            return _answer(outcomes) | {"clientCalls": calls}

    async def second_leg(
        self,
        request: HttpRequest,
        widget: AbstractWidget,
        interval: int,
        client_results: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Finish a first leg with the browser's results; ``adelete`` lets only one leg do so."""
        key = self._key("pending", request, widget)
        pending = await cache.aget(key)
        recipe = readable_recipe(widget)
        if pending is None or recipe is None or not await cache.adelete(key):
            raise WidgetRequestError(409, "no refresh is waiting for these results")
        async with self._given_back_on_a_crash(request, widget, pending.get("wait")):
            results, statuses = dict(pending["results"]), dict(pending["statuses"])
            for call in pending["waiting"]:
                if call in client_results:
                    results[call], statuses[call] = client_results[call], ReplayStatus.OK
                else:
                    statuses[call] = ReplayStatus.FAILED
            outcomes = await self._evaluate(widget, recipe, results, statuses, pending["at"])
            await self._keep_shown(request, widget, outcomes, interval)
            return _answer(outcomes)

    async def let_one_through(self, request: HttpRequest, widget: AbstractWidget) -> None:
        """Give back this viewer's refresh of the interval, as the data or widget has changed."""
        await cache.adelete(self._key("wait", request, widget))

    async def last_shown(
        self, request: HttpRequest, widget: AbstractWidget
    ) -> dict[str, ReplayResult] | None:
        """What this viewer's last refresh answered, while the floor holds the next one back."""
        kept = await cache.aget(self._key("shown", request, widget))
        if kept is None:
            return None
        return {at: ReplayResult(ReplayStatus(status), value) for at, status, value in kept}

    def _allowed(self, call: RecipeCall, status: ReplayStatus) -> ReplayStatus:
        """``status``, or a refusal where the host no longer names this browser tool."""
        if status is ReplayStatus.CLIENT and call.tool not in self._mount.client_tools:
            return ReplayStatus.REFUSED
        return status

    async def _keep_shown(
        self,
        request: HttpRequest,
        widget: AbstractWidget,
        outcomes: Mapping[str, ReplayResult],
        interval: int,
    ) -> None:
        kept = [(at, str(result.status), result.value) for at, result in outcomes.items()]
        await cache.aset(self._key("shown", request, widget), kept, interval)

    async def _spend(
        self, request: HttpRequest, widget: AbstractWidget, interval: int
    ) -> list[Any]:
        """The stored wait: its end, and an id, as two may end at once. Refuses while one runs."""
        key, now = self._key("wait", request, widget), time.time()
        wait = [now + interval, uuid4().hex]
        if await cache.aadd(key, wait, interval):
            return wait
        until, _ = await cache.aget(key, (now, None))
        raise WidgetRequestError(
            429, "this widget was refreshed moments ago", retry_after=max(1, math.ceil(until - now))
        )

    @contextlib.asynccontextmanager
    async def _given_back_on_a_crash(
        self, request: HttpRequest, widget: AbstractWidget, wait: list[Any] | None
    ) -> AsyncGenerator[None]:
        """Cancelled is no crash: a page that reloads in a loop would run the tools each time."""
        try:
            yield
        except Exception:
            key = self._key("wait", request, widget)
            try:
                if await cache.aget(key) == wait:
                    await cache.adelete(key)
            except Exception as error:
                _logger.error(
                    "The wait of widget %s could not be given back: %s",
                    widget.pk,
                    type_names(error),
                )
            raise

    async def _evaluate(
        self,
        widget: AbstractWidget,
        recipe: Recipe,
        results: Mapping[str, Any],
        statuses: Mapping[str, ReplayStatus],
        at: datetime.datetime,
    ) -> dict[str, ReplayResult]:
        evaluated = await asyncio.to_thread(self._mount.evaluator.evaluate, recipe, results, at=at)
        outcomes = {}
        for pointer, path in sorted(recipe.paths.items()):
            stopped = _stopped(path, statuses)
            error = evaluated[pointer].error
            if stopped is None and error is not None:
                # The code alone: the message and the pointer may quote the viewer's data.
                _logger.warning("A path of widget %s gave no value: %s", widget.pk, error.code)
            outcomes[pointer] = (
                evaluated[pointer].result if stopped is None else ReplayResult(stopped)
            )
        return outcomes

    def _key(self, kind: str, request: HttpRequest, widget: AbstractWidget) -> str:
        """Hashed, as a cache may refuse a long key. Workers up to 0.149.0 read ``floor``."""
        version = None if kind == "wait" else widget.version
        viewer = str(request.user.pk)
        parts = [self._namespace, widget._meta.label, str(widget.pk), version, viewer]
        digest = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
        return f"django-ag-ui:widget:{kind}:{digest}"


def _stopped(path: RecipePath, statuses: Mapping[str, ReplayStatus]) -> ReplayStatus | None:
    """Why a path cannot be computed yet, or ``None`` when each call it reads answered."""
    read = {statuses[call] for call in path.calls}
    return next((status for status in _WORST_FIRST if status in read), None)


def _answer(outcomes: Mapping[str, ReplayResult]) -> dict[str, Any]:
    paths = []
    for pointer, result in outcomes.items():
        entry = {"path": pointer, "status": str(result.status)}
        paths.append(entry | ({"value": result.value} if result.status == ReplayStatus.OK else {}))
    return {"paths": paths}


__all__ = ["WidgetRefresher"]
