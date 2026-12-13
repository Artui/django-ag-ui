from __future__ import annotations

import asyncio
import threading

import pytest
from django.http import HttpRequest, JsonResponse
from django.test import AsyncClient, override_settings
from django.urls import path
from django_spec_agents.contrib.store.models import StoredRunEvent

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from tests.agent.test_queued_start import _server
from tests.agent.test_run_behind_sync_middleware import _BEHIND_IT
from tests.authed_request_factory import authenticated_user

_SERVER = _server()


async def fire(request: HttpRequest) -> JsonResponse:
    started = await AGUIHeadlessRunner(_SERVER).start(
        "helper", "hi", authenticated_user(), timeout=5
    )
    return JsonResponse({"run": started.run_id})


class Urls:
    urlpatterns = [path("fire/", fire)]


async def _ended_with() -> str:
    while True:
        types = [row.event["type"] async for row in StoredRunEvent.objects.order_by("seq")]
        if types and types[-1] in {"RUN_FINISHED", "RUN_ERROR"}:
            return types[-1]
        await asyncio.sleep(0.01)


@pytest.mark.django_db(transaction=True)
def test_a_fire_and_forget_headless_start_outlives_the_view_behind_a_sync_only_middleware() -> None:
    seen: list[object] = []

    async def post() -> None:
        with override_settings(MIDDLEWARE=_BEHIND_IT, ROOT_URLCONF=Urls):
            seen.append((await AsyncClient().post("/fire/")).status_code)
            try:
                seen.append(await asyncio.wait_for(_ended_with(), 10))
            except TimeoutError:
                seen.append("never ended")

    caller = threading.Thread(target=lambda: asyncio.run(post()), daemon=True)
    caller.start()
    caller.join(15)
    assert not caller.is_alive(), "the run never ended once its view returned"
    assert seen == [200, "RUN_FINISHED"]
