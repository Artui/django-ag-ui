from __future__ import annotations

import asyncio
import threading

import pytest
from django.http import HttpRequest, JsonResponse
from django.test import AsyncClient, override_settings
from django.urls import path

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.queued_start import start_from_sync
from tests.agent.test_queued_start import _server
from tests.authed_request_factory import authenticated_user

_SERVER = _server()


def fire(request: HttpRequest) -> JsonResponse:
    started = start_from_sync(
        AGUIHeadlessRunner(_SERVER), "helper", "hi", authenticated_user(), timeout=5
    )
    return JsonResponse({"run": started.run_id})


class Urls:
    urlpatterns = [path("fire/", fire)]


@pytest.mark.django_db(transaction=True)
def test_a_sync_view_awaits_its_headless_run_without_deadlocking() -> None:
    statuses: list[int] = []

    async def post() -> None:
        with override_settings(ROOT_URLCONF=Urls):
            statuses.append((await AsyncClient().post("/fire/")).status_code)

    caller = threading.Thread(target=lambda: asyncio.run(post()), daemon=True)
    caller.start()
    caller.join(15)
    assert not caller.is_alive(), "the sync view is stuck awaiting its own run"
    assert statuses == [200]
