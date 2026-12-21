from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import ImproperlyConfigured
from django_spec_agents.registry.tool_registry import ToolRegistry
from jsonschema import Draft202012Validator
from pydantic_ai.models.test import TestModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.mentions import MentionMatch
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.mentions.people import People

_SCHEMA = json.loads(
    (Path(__file__).parent.parent / "fixtures/contract/mentions.schema.json").read_text()
)


class _Throttle:
    def __init__(self, wait: int | None = 7) -> None:
        self.wait = wait
        self.asked = 0

    def consume(self, request: Any) -> int | None:
        self.asked += 1
        return self.wait


def _server(*sources: Any, **kwargs: Any) -> AGUIServer:
    options = {"csrf_exempt": True, "mentions": sources} | kwargs
    return AGUIServer(ToolRegistry(), model=TestModel(), **options)


async def _get(
    server: AGUIServer,
    query: dict[str, str] | None = None,
    *,
    method: str = "get",
    user: Any = None,
) -> Any:
    route = next((p for p in server.urls[0] if p.name == "mentions"), None)
    assert route is not None, "the mount serves no mentions/ route"
    assert str(route.pattern) == "mentions/"
    request = getattr(AuthedAsyncRequestFactory(), method)("/agent/mentions/", query or {})
    if user is not None:
        request.user = user
    return await route.callback(request)


def _valid(response: Any, definition: str) -> Any:
    """The body, once the contract's own schema accepts it."""
    assert response.status_code == 200
    body = json.loads(response.content)
    schema = {"$ref": f"#/$defs/{definition}", "$defs": _SCHEMA["$defs"]}
    Draft202012Validator(schema).validate(body)
    return body


async def test_the_bare_url_answers_the_triggers() -> None:
    threads = People(kind="thread").source(name="threads", trigger="#", label="Conversations")

    body = _valid(await _get(_server(People().source(), threads)), "triggers")

    assert body == [
        {"name": "people", "trigger": "@", "label": "People"},
        {"name": "threads", "trigger": "#", "label": "Conversations"},
    ]


async def test_a_search_answers_the_matches_and_leaves_an_absent_description_out() -> None:
    found = [
        MentionMatch(id="42", kind="person", label="Ana Silva", description="Sales"),
        MentionMatch(id="7", kind="team", label="Analytics"),
    ]
    seen: list[Any] = []

    async def search(request: Any, query: str) -> Any:
        seen.append((request.user.pk, query))
        return found

    server = _server(People().source(kinds=("person", "team"), search=search))

    body = _valid(await _get(server, {"trigger": "people", "q": "an"}), "matches")

    assert body == [
        {"id": "42", "kind": "person", "label": "Ana Silva", "description": "Sales"},
        {"id": "7", "kind": "team", "label": "Analytics"},
    ]
    assert seen == [(1, "an")]


@pytest.mark.parametrize("query", [{"trigger": "people", "q": ""}, {"trigger": "people"}])
async def test_an_empty_query_asks_for_suggestions(query: dict[str, str]) -> None:
    people = People()

    assert len(_valid(await _get(_server(people.source()), query), "matches")) == 1
    assert people.queries == [""]


@pytest.mark.parametrize("name", ["teams", "", "@"])
async def test_an_unknown_name_is_not_found(name: str) -> None:
    people = People()

    response = await _get(_server(people.source()), {"trigger": name, "q": "a"})

    assert (response.status_code, people.queries) == (404, [])


async def test_a_query_over_the_limit_matches_nothing_and_is_not_searched() -> None:
    people = People()
    server = _server(people.source())

    at_limit = _valid(await _get(server, {"trigger": "people", "q": "a" * 200}), "matches")
    over = _valid(await _get(server, {"trigger": "people", "q": "a" * 201}), "matches")

    assert (len(at_limit), over) == (1, [])
    assert people.queries == ["a" * 200]


async def test_at_most_fifty_matches_are_sent() -> None:
    people = People({str(n): "" for n in range(60)})

    body = _valid(await _get(_server(people.source()), {"trigger": "people"}), "matches")

    assert [row["id"] for row in body] == [str(n) for n in range(50)]


async def test_a_match_of_an_undeclared_kind_is_left_out_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    found = [MentionMatch(id="1", kind=kind, label="x") for kind in ("team", "person")]
    server = _server(People().source(search=lambda request, query: found))

    with caplog.at_level(logging.ERROR, logger="django_ag_ui.mentions"):
        body = _valid(await _get(server, {"trigger": "people"}), "matches")

    assert [row["kind"] for row in body] == ["person"]
    assert "'people' offered kinds it does not declare: ['team']" in caplog.text


@pytest.mark.django_db(transaction=True)
async def test_a_search_may_answer_with_a_lazy_read_of_the_orm() -> None:
    await User.objects.acreate(username="ana")

    def search(request: Any, query: str) -> Any:
        users = User.objects.filter(username__startswith=query)
        return (MentionMatch(id=str(u.pk), kind="person", label=u.username) for u in users)

    server = _server(People().source(search=search))

    body = _valid(await _get(server, {"trigger": "people", "q": "a"}), "matches")
    assert [row["label"] for row in body] == ["ana"]


async def test_an_anonymous_caller_is_refused_before_the_method_is_read() -> None:
    server = _server(People().source())

    assert (await _get(server, user=AnonymousUser())).status_code == 401
    assert (await _get(server, method="post", user=AnonymousUser())).status_code == 401
    assert (await _get(server, method="post")).status_code == 405


async def test_the_mounts_own_policy_gates_the_route() -> None:
    people = People()
    open_to_all = _server(people.source(), require_authenticated=False)
    refusing = _server(people.source(), authorize=lambda request: False)
    named = _server(
        people.source(), get_user=lambda request: SimpleNamespace(is_authenticated=True, pk=9)
    )

    assert (await _get(open_to_all, user=AnonymousUser())).status_code == 200
    assert (await _get(refusing)).status_code == 403
    await _get(named, {"trigger": "people"}, user=AnonymousUser())
    assert people.requests[-1].user.pk == 9


async def test_a_throttled_search_answers_429_and_never_reaches_the_source() -> None:
    people, throttle = People(), _Throttle()
    server = _server(people.source(), mentions_throttle=throttle)

    response = await _get(server, {"trigger": "people", "q": "a"})

    assert (response.status_code, response["Retry-After"]) == (429, "7")
    assert json.loads(response.content) == {"error": "rate limited", "retry_after": 7}
    assert people.queries == []


async def test_a_throttle_that_allows_lets_the_search_through() -> None:
    server = _server(People().source(), mentions_throttle=_Throttle(None))

    assert (await _get(server, {"trigger": "people"})).status_code == 200


async def test_the_trigger_list_does_not_spend_the_throttle() -> None:
    throttle = _Throttle()

    assert (await _get(_server(People().source(), mentions_throttle=throttle))).status_code == 200
    assert throttle.asked == 0


def test_an_async_throttle_is_refused() -> None:
    class Async:
        async def consume(self, request: Any) -> int | None:
            return None

    with pytest.raises(ImproperlyConfigured, match="allow the search"):
        _server(People().source(), mentions_throttle=Async()).urls  # noqa: B018
