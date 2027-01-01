from __future__ import annotations

import json
from collections.abc import Callable
from io import StringIO
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.checks import WARNING, CheckMessage, Tags, run_checks
from django.core.management import call_command
from django.core.management.base import SystemCheckError
from django.urls import path
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer
from tests.answers.test_answers_server import _drain, _Model, _server

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def mounted(settings: Any, tmp_path: Any) -> Callable[[Any], None]:
    """Serves a server at ``mount/``, behind the session middleware a project runs."""
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.file"
    settings.SESSION_FILE_PATH = str(tmp_path)
    settings.MIDDLEWARE = [
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
    ]

    def mount(server: Any) -> None:
        settings.ROOT_URLCONF = (path("mount/", server.urls),)

    return mount


def _chat(store: Any, **kwargs: Any) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(), model=TestModel(), conversation_store=store, csrf_exempt=False, **kwargs
    )


def _turn(run_id: str) -> dict[str, Any]:
    return {
        "threadId": "t1",
        "runId": run_id,
        "state": {},
        "messages": [{"id": f"{run_id}-user", "role": "user", "content": "hello"}],
        "tools": [],
        "context": [],
        "forwardedProps": {},
    }


def _store_warnings() -> list[CheckMessage]:
    """This package's urls warnings, of either mount."""
    return [m for m in run_checks(tags=[Tags.urls]) if str(m.id).startswith("django_ag_ui.")]


def _scoped(store: Any, scope: str = "chat") -> ScopedConversationStore:
    return ScopedConversationStore(store, scope=scope)


class _HostSessionStore(DjangoSessionConversationStore):
    """A project's own store over the session, which Django saves no later."""


@pytest.mark.parametrize("run_store", [None, DefaultRunStore], ids=["no-run-store", "run-store"])
@pytest.mark.parametrize(
    ("store", "listed", "read", "warned"),
    [
        (DjangoSessionConversationStore, [], 404, ["django_ag_ui.W003"]),
        (DefaultConversationStore, ["t1"], 200, []),
    ],
    ids=["session", "model-backed"],
)
async def test_the_mount_warned_of_is_the_one_whose_thread_is_gone_after_its_run(
    store: Any,
    listed: list[str],
    read: int,
    warned: list[str],
    run_store: Any,
    mounted: Any,
    async_client: Any,
) -> None:
    mounted(_chat(store(), run_store=run_store() if run_store else None))
    ana = await sync_to_async(get_user_model().objects.create_user)("ana")
    await sync_to_async(async_client.force_login)(ana)

    for run_id in ("r1", "r2"):
        posted = await async_client.post("/mount/", _turn(run_id), content_type="application/json")
        assert posted.streaming
        assert "RUN_FINISHED" in await _drain(posted)

        index = json.loads((await async_client.get("/mount/threads/")).content)
        assert [thread["thread_id"] for thread in index["threads"]] == listed
        assert (await async_client.get("/mount/threads/t1/")).status_code == read

    assert [warning.id for warning in await sync_to_async(_store_warnings)()] == warned


@pytest.mark.parametrize(
    "store",
    [
        DjangoSessionConversationStore(),
        _HostSessionStore(),
        _scoped(DjangoSessionConversationStore()),
        _scoped(_scoped(DjangoSessionConversationStore()), scope="outer"),
    ],
    ids=["session", "subclass", "scoped", "scoped-twice"],
)
def test_the_urls_check_warns_once_of_a_chat_mount_on_the_session(
    store: Any, mounted: Any, settings: Any
) -> None:
    mounted(_chat(store, namespace="support"))

    (warning,) = _store_warnings()

    assert warning.id == "django_ag_ui.W003"
    assert warning.level == WARNING
    assert "'support': DjangoSessionConversationStore never keeps a chat's thread" in warning.msg
    assert warning.hint is not None
    assert "DefaultConversationStore of django_spec_agents.contrib.store" in warning.hint
    assert "django_ag_ui.W003" in warning.hint
    settings.SILENCED_SYSTEM_CHECKS = ["django_ag_ui.W002"]
    assert not warning.is_silenced()
    settings.SILENCED_SYSTEM_CHECKS = [warning.id]
    assert warning.is_silenced()


@pytest.mark.parametrize(
    "store",
    [
        DefaultConversationStore(),
        _scoped(DefaultConversationStore()),
        NullConversationStore(),
        None,
    ],
    ids=["model-backed", "scoped", "null", "omitted"],
)
def test_the_urls_check_passes_a_chat_mount_whose_store_is_not_the_session(
    store: Any, mounted: Any
) -> None:
    mounted(_chat(store))

    assert _store_warnings() == []


def test_an_answers_mount_on_the_session_is_warned_of_only_as_one(mounted: Any) -> None:
    mounted(_server(_Model(), conversation_store=DjangoSessionConversationStore()))

    assert [warning.id for warning in _store_warnings()] == ["django_ag_ui.W002"]


def test_manage_check_fails_on_the_warning_only_when_told_to(mounted: Any) -> None:
    mounted(_chat(DjangoSessionConversationStore()))
    printed = StringIO()

    call_command("check", tags=[Tags.urls], stderr=printed)

    assert "django_ag_ui.W003" in printed.getvalue()
    with pytest.raises(SystemCheckError, match="django_ag_ui.W003"):
        call_command("check", tags=[Tags.urls], fail_level="WARNING")
