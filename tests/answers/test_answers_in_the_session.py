from __future__ import annotations

import json
from collections.abc import Callable
from importlib import import_module
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.core.checks import WARNING, CheckMessage, Tags, run_checks
from django.urls import path
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.django_session_conversation_store import (
    DjangoSessionConversationStore,
)
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.scoped_conversation_store import ScopedConversationStore

from django_ag_ui import AnswersServer
from tests.answers.test_answers_server import _drain, _Model, _server

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def mounted(settings: Any, tmp_path: Any) -> Callable[[AnswersServer], None]:
    """Serves a server at ``mount/``, behind the session middleware a project runs."""
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.file"
    settings.SESSION_FILE_PATH = str(tmp_path)
    settings.MIDDLEWARE = [
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
    ]

    def mount(server: AnswersServer) -> None:
        settings.ROOT_URLCONF = (path("mount/", server.urls),)

    return mount


@pytest.mark.parametrize(
    ("store", "runs", "kept"),
    [(DjangoSessionConversationStore, 3, 404), (DefaultConversationStore, 1, 200)],
)
async def test_a_second_post_pays_again_only_when_the_session_keeps_the_answers(
    store: Any, runs: int, kept: int, mounted: Any, async_client: Any, settings: Any
) -> None:
    model = _Model()
    mounted(_server(model, conversation_store=store()))
    ana = await sync_to_async(get_user_model().objects.create_user)("ana")
    await sync_to_async(async_client.force_login)(ana)
    url = "/mount/answers/explain/"
    ran, read = 0, []

    for _ in range(3):
        posted = await async_client.post(url, {"subject": "42"}, content_type="application/json")
        assert posted.status_code == 200
        if posted.streaming:
            assert "RUN_FINISHED" in await _drain(posted)
            ran += 1
        read.append((await async_client.get(url, {"subject": "42"})).status_code)

    assert (ran, len(model.calls)) == (runs, runs)
    assert read == [kept] * 3
    key = async_client.cookies[settings.SESSION_COOKIE_NAME].value
    saved = import_module(settings.SESSION_ENGINE).SessionStore(key).load()
    assert "_auth_user_id" in saved
    assert "answer 1" not in json.dumps(saved)


class _HostSessionStore(DjangoSessionConversationStore):
    """A project's own store over the session, which Django saves no later."""


def _scoped(store: Any) -> ScopedConversationStore:
    return ScopedConversationStore(store, scope="answers")


def _store_warnings() -> list[CheckMessage]:
    return [m for m in run_checks(tags=[Tags.urls]) if m.id == "django_ag_ui.W002"]


@pytest.mark.parametrize(
    "store",
    [
        DjangoSessionConversationStore(),
        _HostSessionStore(),
        _scoped(DjangoSessionConversationStore()),
        ScopedConversationStore(_scoped(DjangoSessionConversationStore()), scope="outer"),
    ],
    ids=["session", "subclass", "scoped", "scoped-twice"],
)
def test_the_urls_check_warns_of_a_mount_whose_answers_the_session_loses(
    store: Any, mounted: Any, settings: Any
) -> None:
    mounted(_server(_Model(), conversation_store=store, namespace="explain"))

    (warning,) = _store_warnings()

    assert warning.level == WARNING
    assert "'explain': DjangoSessionConversationStore never keeps an answer" in warning.msg
    assert warning.hint is not None
    assert "DefaultConversationStore of django_spec_agents.contrib.store" in warning.hint
    settings.SILENCED_SYSTEM_CHECKS = [warning.id]
    assert warning.is_silenced()


@pytest.mark.parametrize(
    "store",
    [DefaultConversationStore(), _scoped(DefaultConversationStore()), NullConversationStore()],
    ids=["model-backed", "scoped", "null"],
)
def test_the_urls_check_passes_a_store_that_keeps_answers_or_says_it_keeps_none(
    store: Any, mounted: Any
) -> None:
    mounted(_server(_Model(), conversation_store=store))

    assert _store_warnings() == []
