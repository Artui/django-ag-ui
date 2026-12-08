from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django_spec_agents.guides import Guide
from django_spec_agents.registry.tool_registry import ToolRegistry

from django_ag_ui import AGUIServer
from tests.skillapp.models import Tenant, TenantSkill, TenantSkillPolicy
from tests.skillapp.people import member, request_as, skill
from tests.skills.test_user_skills_mount import _IDLE, _calling, _events, _routes

_NOTES = Guide("notes", "Taking notes.", "Write the guide's way.")


def _server(model: Any, **kwargs: Any) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(), model=model, skill_policy=TenantSkillPolicy(), guides=[_NOTES], **kwargs
    )


@pytest.mark.django_db
def test_the_editor_refuses_a_guides_name() -> None:
    ann = member("ann", Tenant.objects.create(name="acme"))
    body = {"name": "notes", "description": "Mine.", "body": "Shorter."}
    response = _routes(_server(_IDLE, skill_editor=True))["skill_editor"](
        request_as(ann, "post", body)
    )
    assert response.status_code == 400
    assert not TenantSkill.objects.exists()


@pytest.mark.django_db(transaction=True)
async def test_a_stored_skill_predating_a_guide_of_its_name_is_left_out() -> None:
    ann = await sync_to_async(member)("ann", await sync_to_async(Tenant.objects.create)(name="a"))
    await sync_to_async(skill)(ann.member.tenant, "notes")
    await sync_to_async(skill)(ann.member.tenant, "other")
    seen: list[str] = []
    stream = await _events(_server(_calling("nothing", {}, seen)), ann)
    assert stream[-1]["type"] == "RUN_FINISHED"
    assert "- notes: Taking notes." in seen[0]
    assert "- other:" in seen[0]
    assert "When notes applies." not in seen[0]


@pytest.mark.django_db(transaction=True)
async def test_a_pick_of_a_user_only_skill_sharing_a_guides_name_reads_nothing() -> None:
    ann = await sync_to_async(member)("ann", await sync_to_async(Tenant.objects.create)(name="a"))
    await sync_to_async(skill)(ann.member.tenant, "notes", model_invocable=False)
    seen: list[str] = []
    await _events(_server(_calling("nothing", {}, seen)), ann, "/notes")
    assert "The secret steps of notes." not in seen[0]
