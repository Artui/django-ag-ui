from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django.test import AsyncRequestFactory, RequestFactory
from django_spec_agents.persistence.utils import owner_id_for

from django_ag_ui.answers.shared_run import (
    SharedOwner,
    sentinel,
    shared_deps,
    shared_requests,
    tool_request_for,
)
from tests.authed_request_factory import authenticated_user

_FACTORIES = [RequestFactory, AsyncRequestFactory]


def _reader(factory: type) -> HttpRequest:
    request = factory().post(
        "/answers/explain/?subject=7",
        data={"subject": "7"},
        content_type="application/json",
        secure=True,
        headers={
            "authorization": "Bearer reader-token",
            "x-api-key": "reader-key",
            "cookie": "sessionid=reader-session; csrftoken=abc",
        },
    )
    reader = authenticated_user(pk=42, username="reader")

    async def auser() -> Any:
        return reader

    request.user = reader
    request.auser = auser
    request.session = SimpleNamespace(session_key="reader-session")
    assert request.headers["Authorization"] and request.COOKIES
    return request


def _service_user() -> SimpleNamespace:
    return SimpleNamespace(is_authenticated=True, pk=9, username="answers-bot")


def test_shared_owner_is_authenticated_with_no_permission() -> None:
    owner = SharedOwner("shared:board")
    assert owner.is_authenticated and not owner.is_anonymous
    assert not owner.is_staff and not owner.is_superuser
    assert not owner.has_perm("board.view_event")
    assert not owner.has_perms(["board.view_event"])
    assert not owner.has_module_perms("board")
    assert str(owner) == "shared:board"


def test_sentinel_names_the_mount_and_the_service_user() -> None:
    assert sentinel("board") == "shared:board"
    assert sentinel("board", _service_user()) == "shared:board:9"


def test_two_mounts_or_two_service_users_give_two_sentinels() -> None:
    other = SimpleNamespace(pk=10)
    assert sentinel("board") != sentinel("wiki")
    assert sentinel("board", _service_user()) != sentinel("board", other)
    assert sentinel("board", _service_user()) != sentinel("board")


def test_a_mount_id_with_a_colon_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="may not contain"):
        sentinel("board:9")


@pytest.mark.parametrize("factory", _FACTORIES)
def test_the_run_request_resolves_to_the_sentinel(factory: type) -> None:
    run, _ = shared_requests(_reader(factory), "shared:board", AnonymousUser())
    assert owner_id_for(run) == "shared:board"
    assert isinstance(run.user, SharedOwner)


@pytest.mark.parametrize("factory", _FACTORIES)
async def test_the_run_request_auser_is_the_shared_owner(factory: type) -> None:
    run, _ = shared_requests(_reader(factory), "shared:board", AnonymousUser())
    assert isinstance(await run.auser(), SharedOwner)


@pytest.mark.parametrize("factory", _FACTORIES)
def test_the_run_request_carries_the_tool_request(factory: type) -> None:
    reader = _reader(factory)
    run, tool = shared_requests(reader, "shared:board", AnonymousUser())
    assert tool_request_for(run) is tool
    assert tool_request_for(reader) is None
    assert tool_request_for(tool) is None


@pytest.mark.parametrize("factory", _FACTORIES)
def test_the_tool_request_is_anonymous_by_default(factory: type) -> None:
    _, tool = shared_requests(_reader(factory), "shared:board", AnonymousUser())
    assert owner_id_for(tool) is None
    assert isinstance(tool.user, AnonymousUser)


@pytest.mark.parametrize("factory", _FACTORIES)
async def test_the_tool_request_is_the_service_user_with_shared_user(factory: type) -> None:
    user = _service_user()
    _, tool = shared_requests(_reader(factory), sentinel("board", user), user)
    assert owner_id_for(tool) == "9"
    assert await tool.auser() is user


@pytest.mark.parametrize("factory", _FACTORIES)
def test_the_tool_request_carries_no_credential(factory: type) -> None:
    _, tool = shared_requests(_reader(factory), "shared:board", AnonymousUser())
    assert not hasattr(tool, "session")
    assert tool.COOKIES == {}
    assert set(tool.headers) == {"Host"}
    assert "REMOTE_ADDR" not in tool.META
    raw = [name for name, _ in getattr(tool, "scope", {}).get("headers", [])]
    assert raw in ([], [b"host"])


@pytest.mark.parametrize("factory", _FACTORIES)
def test_the_tool_request_keeps_host_scheme_and_path(factory: type) -> None:
    reader = _reader(factory)
    _, tool = shared_requests(reader, "shared:board", AnonymousUser())
    assert tool.get_host() == reader.get_host() == "testserver"
    assert tool.scheme == "https"
    assert tool.path == reader.path
    assert tool.method == "POST"
    assert tool.body == b""


@pytest.mark.parametrize("factory", _FACTORIES)
def test_the_reader_request_is_not_mutated(factory: type) -> None:
    reader = _reader(factory)
    before = dict(reader.__dict__)
    shared_requests(reader, "shared:board", AnonymousUser())
    assert reader.__dict__ == before
    assert owner_id_for(reader) == "42"


@pytest.mark.parametrize("factory", _FACTORIES)
def test_shared_deps_never_see_the_shared_owner(factory: type) -> None:
    run, tool = shared_requests(_reader(factory), "shared:board", AnonymousUser())
    deps = shared_deps(tool)
    assert isinstance(deps.user, AnonymousUser)
    assert deps.ip_address is None
    assert deps.call_context == {"request": tool}
    assert not isinstance(deps.call_context["request"].user, SharedOwner)
    assert deps.call_context["request"] is not run


@pytest.mark.parametrize("factory", _FACTORIES)
def test_the_tool_request_keeps_a_proxied_scheme(factory: type, settings: Any) -> None:
    settings.SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    reader = factory().get("/answers/", headers={"x-forwarded-proto": "https"})
    _, tool = shared_requests(reader, "shared:board", AnonymousUser())
    assert reader.scheme == tool.scheme == "https"
    assert "x-forwarded-proto" not in {name.lower() for name in tool.headers}


def test_shared_deps_carry_the_service_user() -> None:
    user = _service_user()
    _, tool = shared_requests(_reader(RequestFactory), sentinel("board", user), user)
    deps = shared_deps(tool)
    assert deps.user is user
    assert deps.call_context["request"].user is user
