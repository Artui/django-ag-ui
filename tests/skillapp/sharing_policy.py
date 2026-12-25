from __future__ import annotations

from collections.abc import Iterable

from django.http import HttpRequest
from django_spec_agents.skills import InvalidSkillError, SkillScope

from tests.skillapp.models import Member, TenantSkill, TenantSkillPolicy


class SharingPolicy(TenantSkillPolicy):
    """The policy `docs/user-skills.md` shows, where a caller may also have no tenant."""

    def visible(self, request: HttpRequest) -> Iterable[TenantSkill]:
        if _member(request.user) is None:
            return TenantSkill.objects.none()
        return super().visible(request)

    def can_write(self, request: HttpRequest, skill: TenantSkill) -> bool:
        return _member(request.user) is not None and super().can_write(request, skill)

    def new_skill(self, request: HttpRequest) -> TenantSkill:
        member = _member(request.user)
        return TenantSkill() if member is None else super().new_skill(request)

    def scope(self, request: HttpRequest, skill: TenantSkill) -> SkillScope:
        return "shared" if skill.owner_id is None else "personal"

    def place(self, request: HttpRequest, skill: TenantSkill, scope: SkillScope) -> None:
        if scope == "shared":
            skill.owner = None
            return
        creator = skill.created_by
        member = None if creator is None or not creator.is_active else _member(creator)
        if member is None or member.tenant_id != skill.tenant_id:
            raise InvalidSkillError(
                "Nobody would see this skill, so turn it off instead.", field="scope"
            )
        skill.owner = creator

    def name_taken(self, request: HttpRequest, skill: TenantSkill) -> bool:
        same = TenantSkill.objects.filter(
            tenant_id=skill.tenant_id, owner=skill.owner, name=skill.name
        )
        return same.exclude(pk=skill.pk).exists()


def _member(user: object) -> Member | None:
    return Member.objects.filter(user=user).first()
