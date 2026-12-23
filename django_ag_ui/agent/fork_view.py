from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, cast

from django.http import HttpRequest, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.persistence.types.run_claim import RunClaim
from pydantic_ai import Agent

from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.queued_browser_start import QueuedBrowserStart
from django_ag_ui.agent.refuse_stored import refuse_stored
from django_ag_ui.agent.run_owner import RunOwner
from django_ag_ui.agent.thread_stored_error import ThreadStoredError
from django_ag_ui.agent.utils import give_back


class ForkView(DjangoAGUIView):
    """A mount's ``fork/<run>/``: the mount's own run view, refusing any thread already stored."""

    def __init__(self, mount: DjangoAGUIView, *, queued: QueuedBrowserStart | None) -> None:
        """Share ``mount``'s live runs and collaborators; ``queued`` enqueues an unstored thread."""
        self.__dict__ = {**mount.__dict__, "_queued": queued}
        self._mount = mount

    def _agent(self) -> Agent[Any, Any]:
        return self._mount._agent()

    async def _serve(
        self, request: HttpRequest, run_input: Any, resume_from: str | None
    ) -> HttpResponseBase:
        try:
            return await super()._serve(request, run_input, resume_from)
        except ThreadStoredError:
            body = {
                "error": "resuming that run would overwrite this thread",
                "run_id": resume_from,
                "thread_id": run_input.thread_id,
            }
            return JsonResponse(body, status=409)

    async def _would_overwrite_another_thread(
        self, request: HttpRequest, source_thread_id: str | None, thread_id: str
    ) -> bool:
        """Refuse any stored thread, the source run's own included."""
        await refuse_stored(self._conversation_store, thread_id, request=request)
        return False

    async def _claim(
        self, owner: RunOwner, request: HttpRequest, run_input: Any, resumes: str | None
    ) -> HttpResponseBase | None:
        """Claim as any run does, but look again before it starts: another fork may have ended."""
        runs = self._owning_store(request)
        if runs is None:
            return None
        ids = (run_input.thread_id, run_input.run_id)
        checked = _ForkOwner(
            owner,
            look=lambda: refuse_stored(self._conversation_store, ids[0], request=request),
            release=lambda: give_back(runs, *ids, request=request),
        )
        return await super()._claim(cast("RunOwner", checked), request, run_input, resumes)


class _ForkOwner:
    """A fork's owner while it claims: ``look`` runs once claimed, ``release`` when that raises."""

    def __init__(
        self,
        owner: RunOwner,
        *,
        look: Callable[[], Awaitable[None]],
        release: Callable[[], Awaitable[None]],
    ) -> None:
        self._owner = owner
        self._look = look
        self._release = release
        self.start = owner.start

    async def claim(self, *, resumes: str | None = None) -> RunClaim:
        claim = await self._owner.claim(resumes=resumes)
        if claim.claimed:
            try:
                await self._look()
            except BaseException:
                await self._release()
                raise
        return claim


__all__ = ["ForkView"]
