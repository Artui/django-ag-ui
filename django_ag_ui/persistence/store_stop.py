from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from dataclasses import replace
from uuid import uuid4

from ag_ui.core import ToolMessage
from django.http import HttpRequest, JsonResponse
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.thread_run_state import ThreadRunState

from django_ag_ui.agent.read_row import read_row
from django_ag_ui.agent.unanswered_calls import unanswered_calls
from django_ag_ui.persistence.ends_on_run import ends_on_run
from django_ag_ui.persistence.last_results import last_results
from django_ag_ui.persistence.saved_owner import saved_owner
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.types.stop_post import StopPost
from django_ag_ui.persistence.utils import messages_to_jsonable
from django_ag_ui.persistence.with_saved_run import with_saved_run

_NOT_ITS_END = "the thread does not end on that run"
# A post that another write overtook is judged again, so the same post sent twice is stored once.
_TRIES = 3

_Read = Callable[[], Awaitable[tuple[Conversation | None, ThreadRunState | None]]]


async def store_stop(
    store: ConversationStore,
    thread_id: str,
    post: StopPost,
    read: _Read,
    *,
    request: HttpRequest,
) -> JsonResponse:
    for _ in range(_TRIES):
        answer = await _stored_once(store, thread_id, post, read, request)
        if answer is not None:
            return answer
    return _refused(409, thread_id, _NOT_ITS_END)


async def _stored_once(
    store: ConversationStore, thread_id: str, post: StopPost, read: _Read, request: HttpRequest
) -> JsonResponse | None:
    stored, state = await read()
    if stored is None:
        return JsonResponse({"error": "not found"}, status=404)
    row, mark = split_saved_run(read_row(stored))
    waits = () if state is None else [c.tool_call_id for c in state.waiting if c.kind != "external"]
    if mark is None or mark.run_id != post.run_id or not ends_on_run(mark, state):
        return _refused(409, thread_id, _NOT_ITS_END)
    if mark.waits or waits:
        return _refused(409, thread_id, "that run waits on a person")
    left_open = unanswered_calls(row) & {*mark.left}
    if not left_open and mark.stopped is None:
        return _refused(409, thread_id, "that run left no call open")
    held = {(one.tool_call_id, one.content, one.error) for one in last_results(row)}
    new = [m for m in post.results if (m.tool_call_id, m.content, m.error) not in held]
    refused = [one.tool_call_id for one in new if one.tool_call_id not in left_open]
    if refused:
        error = "that run left no such call open"
        return JsonResponse({"error": error, "calls": refused, "thread_id": thread_id}, status=400)
    if new or mark.stopped != post.stop:
        added = _under_free_ids(new, {message.id for message in row})
        messages = with_saved_run([*row, *added], replace(mark, stopped=post.stop))
        saved = Conversation(
            thread_id, messages_to_jsonable(messages), owner_id=saved_owner(request)
        )
        # Read again last: a run may hold the thread by now, and a plain save overwrites it.
        latest, state = await read()
        if latest is None:
            return JsonResponse({"error": "not found"}, status=404)
        _, now = split_saved_run(read_row(latest))
        if now is None or now.run_id != post.run_id or not ends_on_run(now, state):
            return _refused(409, thread_id, _NOT_ITS_END)
        save_existing = getattr(store, "save_existing", None)
        if not callable(save_existing):
            await store.save(saved, request=request)
        elif not await save_existing(saved, request=request, unchanged_since=stored):
            return None
    stopped = {"run_id": post.run_id, **post.stop.content()}
    return JsonResponse({"thread_id": thread_id, "stopped": stopped})


def _refused(status: int, thread_id: str, error: str) -> JsonResponse:
    return JsonResponse({"error": error, "thread_id": thread_id}, status=status)


def _under_free_ids(results: list[ToolMessage], taken: Collection[str]) -> list[ToolMessage]:
    """``results``, one whose id is taken or blank under a new one."""
    ids, named = {"", *taken}, []
    for one in results:
        free = one if one.id not in ids else one.model_copy(update={"id": str(uuid4())})
        ids.add(free.id)
        named.append(free)
    return named


__all__ = ["store_stop"]
