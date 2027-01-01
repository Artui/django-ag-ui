from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.skills import list_visible_skills
from jsonschema import Draft202012Validator
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer
from tests.skillapp.models import Tenant, TenantSkill, TenantSkillPolicy
from tests.skillapp.people import member, request_as, skill
from tests.skillapp.sharing_policy import SharingPolicy

pytestmark = pytest.mark.django_db

_SCHEMA = json.loads(
    (Path(__file__).parent.parent / "fixtures/contract/skill-editor.schema.json").read_text()
)
_DRAFT = {"name": "triage", "description": "Sort the inbox.", "body": "Read, then sort."}


def _send(
    user: Any,
    method: str = "get",
    body: Any = None,
    *,
    path: str = "",
    policy: Any = None,
    **options: Any,
) -> Any:
    """What the mounted editor answers; ``path`` is below ``skills/editor/``."""
    server = AGUIServer(
        ToolRegistry(),
        model=TestModel(),
        skill_policy=policy or TenantSkillPolicy(),
        skill_editor=True,
        **options,
    )
    route, _, query = path.partition("?")
    patterns, _, _ = server.urls
    match = next(hit for each in patterns if (hit := each.resolve(f"skills/editor/{route}")))
    request = request_as(user, method, body, f"/skills/editor/{route}?{query}")
    return match.func(request, **match.kwargs)


def _list(user: Any, query: str = "?include=readonly", **options: Any) -> list[dict[str, Any]]:
    """The listed skills, checked against the contract."""
    response = _send(user, path=query, **options)
    assert response.status_code == 200
    body = json.loads(response.content)
    schema = {"$ref": "#/$defs/list", "$defs": _SCHEMA["$defs"]}
    Draft202012Validator(schema).validate(body)
    return body["skills"]


@pytest.fixture
def ann() -> User:
    """A member with a skill of her own, beside a company skill only an admin may write."""
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    skill(acme, "ann-notes", ann)
    skill(acme, "house-style")
    skill(Tenant.objects.create(name="other"), "not-hers")
    return ann


def test_a_skill_the_caller_may_not_write_is_read_when_asked_for(ann: User) -> None:
    mine, company = _list(ann)
    assert "editable" not in mine
    assert company == {
        "id": str(TenantSkill.objects.get(name="house-style").pk),
        "name": "house-style",
        "description": "When house-style applies.",
        "body": "The secret steps of house-style.",
        "userInvocable": True,
        "modelInvocable": True,
        "enabled": True,
        "editable": False,
    }


@pytest.mark.parametrize("query", ["", "?include=", "?include=all", "?readonly=1"])
def test_a_request_that_does_not_ask_is_sent_only_what_it_may_write(ann: User, query: str) -> None:
    """An older component offers Edit on every skill it gets."""
    (mine,) = _list(ann, query)
    assert mine["name"] == "ann-notes"
    assert "editable" not in mine


def test_a_read_only_skill_that_is_turned_off_is_read_too(ann: User) -> None:
    TenantSkill.objects.filter(name="house-style").update(enabled=False)
    company = _list(ann)[1]
    assert (company["editable"], company["enabled"]) == (False, False)


def test_a_read_only_skill_offers_no_move(ann: User) -> None:
    """``place`` would take the company skill back as hers, since she created it."""
    TenantSkill.objects.update(created_by=ann)
    mine, company = _list(ann, policy=SharingPolicy())
    assert (mine["scope"], company["scope"]) == ("personal", "shared")
    assert company["scopes"] == []


@pytest.mark.parametrize(
    ("method", "body"),
    [
        ("put", _DRAFT),
        ("patch", {"enabled": False}),
        ("patch", {"enabled": True}),
        ("patch", {"scope": "personal"}),
    ],
)
def test_every_write_to_a_read_only_skill_is_refused(ann: User, method: str, body: Any) -> None:
    TenantSkill.objects.update(created_by=ann)
    company = TenantSkill.objects.filter(name="house-style")
    before = company.values().get()
    path = f"{before['id']}/?include=readonly"

    response = _send(ann, method, body, path=path, policy=SharingPolicy())

    assert response.status_code == 404
    assert b"secret steps" not in response.content
    assert company.values().get() == before


def test_no_route_deletes_a_read_only_skill(ann: User) -> None:
    company = TenantSkill.objects.get(name="house-style")
    assert _send(ann, "delete", path=f"{company.pk}/").status_code == 405
    assert TenantSkill.objects.filter(pk=company.pk).exists()


def test_the_read_only_list_goes_through_the_mounts_request_policy(ann: User) -> None:
    query = "?include=readonly"
    assert _send(AnonymousUser(), path=query).status_code == 401
    assert _send(ann, path=query, authorize=lambda request: False).status_code == 403
    listed = _list(AnonymousUser(), query, get_user=lambda request: ann)
    assert [each["name"] for each in listed] == ["ann-notes", "house-style"]


def test_a_copy_is_an_ordinary_create_that_takes_the_originals_place(ann: User) -> None:
    original = _list(ann)[1]
    sent = {key: original[key] for key in ("name", "description", "userInvocable")}

    made = _send(ann, "post", sent | {"body": "My own steps."})

    assert made.status_code == 201
    TenantSkill.objects.filter(pk=original["id"]).update(body="Changed later.")
    listed = [each for each in _list(ann) if each["name"] == "house-style"]
    assert [(each["body"], each.get("editable")) for each in listed] == [
        ("My own steps.", None),
        ("Changed later.", False),
    ]
    request = request_as(ann)
    (first,) = [
        each
        for each in list_visible_skills(TenantSkillPolicy(), request)
        if each.name == "house-style"
    ]
    assert first.owner == ann
