from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Sequence
from datetime import timedelta
from typing import Any, cast

from ag_ui.core import ToolMessage
from asgiref.sync import markcoroutinefunction
from django.http import (
    HttpRequest,
    HttpResponse,
    HttpResponseNotAllowed,
    JsonResponse,
    StreamingHttpResponse,
)
from django.http.response import HttpResponseBase
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_log_entry import RunLogEntry
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState
from django_spec_agents.persistence.types.watchable_run_store import WatchableRunStore
from django_spec_agents.utils import AuthorizePredicate, GetUser, aauthorize, auth_error_response

from django_ag_ui.agent.client_fold import ClientFold
from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.agent.heartbeat_stream import heartbeat_stream
from django_ag_ui.agent.is_answer_key import is_answer_key
from django_ag_ui.agent.live_feed import LiveFeed
from django_ag_ui.agent.live_runs import LiveRuns
from django_ag_ui.agent.messages_before_run import messages_before_run
from django_ag_ui.agent.replay_head import replay_head
from django_ag_ui.agent.subagent_progress import SUBAGENT_EVENT_NAME
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun
from django_ag_ui.agent.utils import is_queued_input
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.ag_ui_config import AGUIConfig
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.named_messages import named_messages
from django_ag_ui.persistence.stopped_results import stopped_results
from django_ag_ui.persistence.types.thread_activity import ThreadActivity
from django_ag_ui.persistence.types.thread_activity_source import ThreadActivitySource
from django_ag_ui.persistence.utils import messages_from_jsonable
from django_ag_ui.resolve_csrf_exempt import resolve_csrf_exempt

_logger = logging.getLogger("django_ag_ui.agent")

_Opened = Callable[[list[RunLogEntry]], Awaitable[tuple[list[dict[str, Any]], ClientFold]]]

# What the server keeps in a stored thread for itself; an older release logs the second too.
_RECORDS = (GUIDES_OFFERED_EVENT_NAME, SAVED_RUN_ACTIVITY_TYPE)
_TERMINAL = frozenset({"RUN_FINISHED", "RUN_ERROR"})
_PAGE_LIMIT = 100
_MAX_PAGE_LIMIT = 500
_POLL_SECONDS = 0.5
_WAIT = timedelta(seconds=10)
_UNFINISHED = "the run ended without finishing"


class EventsView:
    """``threads/<id>/events/``: a run's log replayed then tailed as SSE, or paged as JSON.

    Any process can serve it from the run store; the owning one follows its live feed."""

    def __init__(
        self,
        run_store: RunStore,
        conversation_store: ConversationStore,
        *,
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
        config: AGUIConfig | None = None,
        live_runs: LiveRuns | None = None,
        thread_activity_source: ThreadActivitySource | None = None,
    ) -> None:
        self._runs = run_store
        self._thread_activity_source = thread_activity_source
        self._watch = (
            cast("WatchableRunStore", run_store)
            if callable(getattr(run_store, "wait", None))
            else None
        )
        self._live = live_runs
        self._conversations = conversation_store
        self._config: AGUIConfig = config if config is not None else build_ag_ui_config()
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = resolve_csrf_exempt(csrf_exempt)
        markcoroutinefunction(cast("Any", self))

    async def __call__(self, request: HttpRequest, thread_id: str) -> HttpResponseBase:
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
        after = _count(request.GET.get("after", "0"), lowest=0)
        if after is None:
            return JsonResponse({"error": "after must be a whole number"}, status=400)
        try:
            served = self._serves(thread_id)
            state = await self._runs.get(thread_id, request=request) if served else None
            run_id = None if state is None else state.active_run_id or state.last_run_id
            if state is None or run_id is None:
                body = {"error": "the thread has no run", "thread_id": thread_id}
                return JsonResponse(body, status=404)
            if "text/event-stream" in request.headers.get("Accept", ""):
                ended = state.active_run_id is None
                return await self._stream(request, thread_id, run_id, ended=ended)
            return await self._page(request, state, run_id, after)
        except AnonymousOperationError:
            return auth_error_response(403)

    def _serves(self, thread_id: str) -> bool:
        """Not an answer's thread: only its ``AnswersServer`` asks who may see the subject."""
        return not is_answer_key(thread_id)

    async def _page(
        self, request: HttpRequest, state: ThreadRunState, run_id: str, after: int
    ) -> HttpResponseBase:
        limit = _count(request.GET.get("limit", str(_PAGE_LIMIT)), lowest=1)
        if limit is None or limit > _MAX_PAGE_LIMIT:
            message = f"limit must be a whole number from 1 to {_MAX_PAGE_LIMIT}"
            return JsonResponse({"error": message}, status=400)
        read = await self._runs.read(run_id, request=request, after=after, limit=limit)
        last = read[-1].seq if read else after
        here = self._stoppable_here(request, state.thread_id, run_id)
        entries = _kept(read, stoppable=here)
        live = state.active_run_id == run_id
        done = not live and len(read) < limit
        etag = f'"{run_id}:{last}:{state.status}{":here" if here else ""}"'
        if request.headers.get("If-None-Match") == etag:
            response: HttpResponseBase = HttpResponse(status=304)
        else:
            response = JsonResponse(
                {
                    "thread_id": state.thread_id,
                    "run_id": run_id,
                    "status": str(state.status),
                    "events": [{"seq": e.seq, "event": e.event} for e in entries],
                    "after": last,
                    "done": done,
                }
            )
        response["ETag"] = etag
        response["Cache-Control"] = "no-cache"
        return response

    async def _stream(
        self, request: HttpRequest, thread_id: str, run_id: str, *, ended: bool
    ) -> HttpResponseBase:
        # The transcript first: a run that ends between the reads is then still in its log.
        stored = await self._stored(request, thread_id, run_id)
        ended = ended and not isinstance(self._conversations, NullConversationStore)
        given = stopped_results(stored, run_id)

        async def opened(read: list[RunLogEntry]) -> tuple[list[dict[str, Any]], ClientFold]:
            answers = (e.event for e in read if e.event.get("type") == "TOOL_CALL_RESULT")
            answered = {event["toolCallId"] for event in answers}
            late = [one for one in given if one.tool_call_id not in answered]
            messages = self._transcript(stored, thread_id, less={one.id for one in late})
            log, thread = _kept(read), ThreadBeforeRun.read(read, messages, ended=ended)
            if thread is None:
                thread = messages_before_run(log, messages or [])
            thread = [m for m in thread if not _is_record(m)]
            # As on the thread's own route, one that is not stored, or was deleted, has none.
            pushed = [] if messages is None else await self._pushed(request, thread_id, thread)
            head, held = replay_head(log, thread, pushed, ended=ended)
            held.late = [_result(one) for one in late]
            return head, held

        feed = None if self._live is None else self._live.find(request, thread_id, run_id)
        if feed is not None:
            frames = self._followed(request, thread_id, run_id, opened, feed)
        else:
            read = await self._runs.read(run_id, request=request)
            frames = self._frames(request, thread_id, run_id, read, opened)
        encoded: AsyncIterator[str] = frames
        if self._config.heartbeat_seconds > 0:
            encoded = heartbeat_stream(frames, interval=self._config.heartbeat_seconds)
        response = StreamingHttpResponse(encoded, content_type="text/event-stream")
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"
        return response

    async def _pushed(
        self, request: HttpRequest, thread_id: str, thread: list[dict[str, Any]]
    ) -> Sequence[ThreadActivity]:
        """The source's activities for ``thread``, listed here; none, and logged, if it fails."""
        if self._thread_activity_source is None:
            return []
        try:
            return list(
                await self._thread_activity_source.activities_for(
                    thread_id, messages=messages_from_jsonable(thread), request=request
                )
            )
        except Exception:
            _logger.exception("django-ag-ui: a replay of %s has no pushed activities", thread_id)
            return []

    async def _stored(
        self, request: HttpRequest, thread_id: str, run_id: str
    ) -> Conversation | None:
        """The stored thread that a replay of the run goes by."""
        return await self._conversations.load(thread_id, request=request)

    @staticmethod
    def _transcript(
        stored: Conversation | None, thread_id: str, *, less: Collection[str]
    ) -> list[dict[str, Any]] | None:
        """The ``stored`` messages a replay goes by; ``None`` with no thread stored."""
        if stored is None:
            return None
        named = named_messages([m for m in stored.messages if not _is_record(m)], thread_id)
        return [m for m in named if m["id"] not in less] if less else named

    async def _frames(
        self,
        request: HttpRequest,
        thread_id: str,
        run_id: str,
        read: list[RunLogEntry],
        opened: _Opened,
    ) -> AsyncIterator[str]:
        woken = False
        while not (log := _kept(read)):
            state = await self._runs.get(thread_id, request=request)
            read = await self._runs.read(run_id, request=request)
            if not _kept(read) and not _live(state, run_id):
                yield _frame(_run_error(state))
                return
            if not _kept(read):
                woken = await self._idle(request, run_id, read[-1].seq if read else 0, woken)
        head, held = await opened(read)
        for event in head:
            yield _frame(event)
        async for entry in self._tail(request, thread_id, run_id, log[0].seq, held):
            yield entry

    async def _followed(
        self,
        request: HttpRequest,
        thread_id: str,
        run_id: str,
        opened: _Opened,
        feed: LiveFeed,
    ) -> AsyncIterator[str]:
        """Subscribed, the log replayed, then the live feed past it, with no further log read."""
        queue = feed.subscribe()
        read = await self._runs.read(run_id, request=request)
        if queue is None:
            async for frame in self._frames(request, thread_id, run_id, read, opened):
                yield frame
            return
        try:
            while not (log := _kept(read)):
                first = await queue.get()
                if first is None:
                    read = await self._runs.read(run_id, request=request)
                    async for frame in self._frames(request, thread_id, run_id, read, opened):
                        yield frame
                    return
                read = first
            head, held = await opened(read)
            for event in head:
                yield _frame(event)
            cursor = log[0].seq
            batch: list[RunLogEntry] | None = log
            while batch is not None:
                for entry in _kept(batch):
                    if entry.seq <= cursor:
                        continue
                    for frame in _sent(held, entry):
                        yield frame
                    cursor = entry.seq
                    if entry.event.get("type") in _TERMINAL:
                        return
                batch = await queue.get()
            async for frame in self._tail(request, thread_id, run_id, cursor, held):
                yield frame
        finally:
            feed.unsubscribe(queue)

    async def _tail(
        self,
        request: HttpRequest,
        thread_id: str,
        run_id: str,
        cursor: int,
        held: ClientFold,
    ) -> AsyncIterator[str]:
        woken = False
        while True:
            # The state before the read: a run seen ended has every entry in that read.
            state = await self._runs.get(thread_id, request=request)
            here = self._stoppable_here(request, thread_id, run_id)
            entries = await self._runs.read(run_id, request=request, after=cursor)
            for entry in _kept(entries, stoppable=here):
                for frame in _sent(held, entry):
                    yield frame
                if entry.event.get("type") in _TERMINAL:
                    return
            if entries:
                cursor, woken = entries[-1].seq, False
            elif not _live(state, run_id):
                yield _frame(_run_error(state))
                return
            else:
                woken = await self._idle(request, run_id, cursor, woken)

    def _stoppable_here(self, request: HttpRequest, thread_id: str, run_id: str) -> bool:
        """Whether a stop is served by this process: the run is live here, on any loop."""
        live = self._live
        return live is not None and live.find_tasks(request, thread_id, run_id) is not None

    async def _idle(self, request: HttpRequest, run_id: str, after: int, woken: bool) -> bool:
        """Until the log may have moved: the store's wait, or a pause once a wake brought none."""
        if self._watch is None or woken:
            await asyncio.sleep(_POLL_SECONDS)
            return False
        return await self._watch.wait(run_id, after=after, timeout=_WAIT, request=request)


def _sent(held: ClientFold, entry: RunLogEntry) -> list[str]:
    """``entry`` as sent, after the results a page stored once the run was over if it ends it."""
    late = held.late if entry.event.get("type") in _TERMINAL else ()
    return [*(_frame(held.sent(e)) for e in late), _frame(held.sent(entry.event), seq=entry.seq)]


def _kept(entries: list[RunLogEntry], *, stoppable: bool = True) -> list[RunLogEntry]:
    """``entries`` less what no client is sent, and the stoppable steps unless ``stoppable``."""
    return [
        entry
        for entry in entries
        if not is_queued_input(entry.event)
        and not ThreadBeforeRun.is_entry(entry.event)
        and (stoppable or not _stoppable_step(entry.event))
    ]


def _stoppable_step(event: dict[str, Any]) -> bool:
    """A step saying a stop is served, which a reader in another process cannot say."""
    value = event.get("value")
    named = event.get("name") == SUBAGENT_EVENT_NAME
    return named and isinstance(value, dict) and value.get("phase") == "stoppable"


def _result(message: ToolMessage) -> dict[str, Any]:
    named = {"messageId": message.id, "toolCallId": message.tool_call_id}
    return {"type": "TOOL_CALL_RESULT", **named, "content": message.content, "role": "tool"}


def _live(state: ThreadRunState | None, run_id: str) -> bool:
    return state is not None and state.active_run_id == run_id


def _count(raw: str, *, lowest: int) -> int | None:
    """``raw`` as an integer of at least ``lowest``, or ``None``."""
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value >= lowest else None


def _run_error(state: ThreadRunState | None) -> dict[str, Any]:
    """The end a replay closes on when its run stopped with no terminal event logged."""
    reason = None if state is None else state.reason or state.status
    return {"type": "RUN_ERROR", "message": _UNFINISHED, "code": str(reason or "interrupted")}


def _frame(event: dict[str, Any], *, seq: int | None = None) -> str:
    data = json.dumps(event, separators=(",", ":"))
    return f"data: {data}\n\n" if seq is None else f"id: {seq}\ndata: {data}\n\n"


def _is_record(message: Any) -> bool:
    return isinstance(message, dict) and message.get("activityType") in _RECORDS


__all__ = ["EventsView"]
