from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from itertools import islice
from typing import Any, cast

from asgiref.sync import markcoroutinefunction, sync_to_async
from django.http import HttpRequest, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize, auth_error_response

from django_ag_ui.agent.types.throttle import Throttle
from django_ag_ui.constants import MAX_MENTION_MATCHES, MAX_MENTION_QUERY_CHARS
from django_ag_ui.mentions.ask_source import ask_source
from django_ag_ui.mentions.types.mention_match import MentionMatch
from django_ag_ui.mentions.types.mention_source import MentionSource
from django_ag_ui.reject_async_throttle import reject_async_throttle
from django_ag_ui.resolve_csrf_exempt import resolve_csrf_exempt

_logger = logging.getLogger("django_ag_ui.mentions")


class MentionsView:
    """What a person may mention in the composer (async, GET, JSON).

    Mounted by [`AGUIServer`][django_ag_ui.AGUIServer] at ``mentions/`` when ``mentions=``
    names a source; it is what ``data-mentions-url`` points at.

    - ``GET mentions/`` answers the triggers, ``[{name, trigger, label}]``.
    - ``GET mentions/?trigger=<name>&q=<text>`` answers what that source's ``search`` found,
      ``[{id, kind, label, description?}]``, or ``404`` for a name no source has. At most 50
      matches are sent, and a ``q`` over 200 characters matches nothing and is not searched.

    It carries the mount's authentication seam (``require_authenticated`` / ``get_user`` /
    ``authorize``), closed by default, and ``search`` gets the request that seam admitted.
    ``throttle`` limits the searches, not the trigger list: a person typing sends many.
    """

    def __init__(
        self,
        sources: Sequence[MentionSource],
        *,
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
        throttle: Throttle | None = None,
    ) -> None:
        self._sources = {source.name: source for source in sources}
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        reject_async_throttle(throttle, allows="search")
        self._throttle = throttle
        self.csrf_exempt = resolve_csrf_exempt(csrf_exempt)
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
        name = request.GET.get("trigger")
        if name is None:
            return JsonResponse([_trigger(s) for s in self._sources.values()], safe=False)
        source = self._sources.get(name)
        if source is None:
            return JsonResponse({"error": "no such trigger"}, status=404)
        throttled = await self._throttled(request)
        if throttled is not None:
            return throttled
        query = request.GET.get("q", "")
        if len(query) > MAX_MENTION_QUERY_CHARS:
            return JsonResponse([], safe=False)
        found = await ask_source(source.search, request, query, read=_first)
        return JsonResponse([_row(match) for match in _resolvable(source, found)], safe=False)

    async def _throttled(self, request: HttpRequest) -> HttpResponseBase | None:
        """Apply the ``throttle`` hook, or ``None`` when the search may proceed."""
        if self._throttle is None:
            return None
        retry_after = await sync_to_async(self._throttle.consume, thread_sensitive=True)(request)
        if retry_after is None:
            return None
        response = JsonResponse({"error": "rate limited", "retry_after": retry_after}, status=429)
        response["Retry-After"] = str(retry_after)
        return response


def _first(found: Iterable[MentionMatch]) -> list[MentionMatch]:
    return list(islice(found, MAX_MENTION_MATCHES))


def _resolvable(source: MentionSource, found: list[MentionMatch]) -> list[MentionMatch]:
    """``found`` without a kind the source does not declare: the run could never resolve it."""
    strays = sorted({match.kind for match in found if match.kind not in source.kinds})
    if strays:
        _logger.error(
            "django-ag-ui: the mention source %r offered kinds it does not declare: %s",
            source.name,
            strays,
        )
    return [match for match in found if match.kind in source.kinds]


def _trigger(source: MentionSource) -> dict[str, Any]:
    return {"name": source.name, "trigger": source.trigger, "label": source.label}


def _row(match: MentionMatch) -> dict[str, Any]:
    row = {"id": match.id, "kind": match.kind, "label": match.label}
    return row if match.description is None else row | {"description": match.description}


__all__ = ["MentionsView"]
