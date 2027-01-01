from __future__ import annotations

import gc
import json
from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.auth.models import User

from django_ag_ui.skills.skill_editor_view import SkillEditorView
from django_ag_ui.skills.utils import ReservingPolicy
from tests.skillapp.models import Tenant, TenantSkill, TenantSkillPolicy
from tests.skillapp.people import member, request_as, skill
from tests.skillapp.sharing_policy import SharingPolicy

pytestmark = pytest.mark.django_db


class _Async(SharingPolicy):
    """Its ``can_write`` is a coroutine function, which every call of is truthy."""

    async def can_write(self, request: Any, skill: TenantSkill) -> bool:  # ty: ignore[invalid-method-override]
        return True


class _AsyncOfTheResult(SharingPolicy):
    """It says yes to a personal skill, and answers a shared one with a coroutine."""

    def can_write(self, request: Any, skill: TenantSkill) -> bool:
        async def yes() -> bool:
            return True

        return yes() if skill.owner_id is None else True  # ty: ignore[invalid-return-type]


@pytest.fixture(autouse=True)
def _every_coroutine_is_closed(recwarn: pytest.WarningsRecorder) -> Any:
    yield
    gc.collect()
    assert not [w for w in recwarn if "never awaited" in str(w.message)]


@pytest.fixture
def ann() -> User:
    acme = Tenant.objects.create(name="acme")
    ann = member("ann", acme)
    skill(acme, "ann-notes", ann, created_by=ann)
    return ann


def _list(policy: Any, user: User) -> dict[str, Any]:
    request = request_as(user, path="/s/?include=readonly")
    return json.loads(SkillEditorView(policy)(request).content)


def test_a_skill_an_async_can_write_answers_for_is_read_only(ann: User) -> None:
    (mine,) = _list(_Async(), ann)["skills"]
    assert (mine["editable"], mine["scopes"]) == (False, [])
    write = request_as(ann, "patch", {"enabled": False})
    assert SkillEditorView(_Async())(write, mine["id"]).status_code == 404
    assert TenantSkill.objects.get().enabled is True


def test_an_async_answer_about_the_result_offers_no_share_and_no_shared_create(ann: User) -> None:
    listed = _list(_AsyncOfTheResult(), ann)
    assert [entry["scopes"] for entry in listed["skills"]] == [[]]
    assert listed["createScopes"] == ["personal"]


def test_the_mounts_policy_passes_no_coroutine_on() -> None:
    mounted = ReservingPolicy(_Async(), [])
    assert mounted.can_write(SimpleNamespace(), TenantSkill()) is False  # ty: ignore[invalid-argument-type]


def test_an_answer_that_is_no_boolean_still_counts(ann: User) -> None:
    class Worded(TenantSkillPolicy):
        def can_write(self, request: Any, skill: TenantSkill) -> bool:
            return "yes"  # ty: ignore[invalid-return-type]

    assert "editable" not in _list(Worded(), ann)["skills"][0]
    assert ReservingPolicy(Worded(), []).can_write(SimpleNamespace(), TenantSkill()) is True  # ty: ignore[invalid-argument-type]
