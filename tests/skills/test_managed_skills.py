from __future__ import annotations

import copy
import gc
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.utils.functional import lazystr
from django_spec_agents import Managed, ManagedLink, who_manages
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.skills import StoredSkills
from jsonschema import Draft202012Validator
from pydantic_ai.models.test import TestModel

from django_ag_ui import AGUIServer
from django_ag_ui.skills import managed_entry as managed_entry_module
from django_ag_ui.skills import utils
from django_ag_ui.skills.utils import ReservingPolicy
from tests.skillapp.models import Tenant, TenantSkill, TenantSkillPolicy
from tests.skillapp.people import member, request_as, skill
from tests.skillapp.sharing_policy import SharingPolicy
from tests.skills.test_user_skills_mount import _events

pytestmark = pytest.mark.django_db

_CONTRACT = Path(__file__).parent.parent / "fixtures/contract"
_BY = {"by": "Northwind"}
_DRAFT = {"name": "triage", "description": "Sort the inbox.", "body": "Read, then sort."}


class _Managing(SharingPolicy):
    """A company skill is the vendor's, and a personal one is nobody's."""

    def managed(self, request: Any, row: TenantSkill) -> Managed | None:
        return Managed(by="Northwind") if row.owner_id is None else None


def _server(policy: Any) -> AGUIServer:
    return AGUIServer(
        ToolRegistry(), model=TestModel(), skill_policy=policy, skill_editor=True, csrf_exempt=True
    )


def _ask(
    policy: Any, user: User, method: str = "get", body: Any = None, *, path: str = "skills/editor/"
) -> Any:
    """The body of the mounted route's answer, checked against the contract."""
    route, _, query = path.partition("?")
    match = next(hit for each in _server(policy).urls[0] if (hit := each.resolve(route)))
    response = match.func(request_as(user, method, body, f"/{route}?{query}"), **match.kwargs)
    answer = json.loads(response.content)
    assert response.status_code in (200, 201), answer
    surface, shape = ("skills", "catalog") if route == "skills/" else ("skill-editor", "list")
    defs = json.loads((_CONTRACT / f"{surface}.schema.json").read_text())["$defs"]
    shape = "skill" if "id" in answer else shape
    Draft202012Validator({"$ref": f"#/$defs/{shape}", "$defs": defs}).validate(answer)
    return answer


def _told(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {row["name"]: row.get("managed", "no key") for row in rows}


def _acme() -> tuple[User, User, TenantSkill]:
    """A member with a skill of her own, an admin, and the company skill."""
    acme = Tenant.objects.create(name="acme")
    ann, boss = member("ann", acme), member("boss", acme, admin=True)
    skill(acme, "ann-notes", ann)
    return ann, boss, skill(acme, "house-style")


def test_the_editor_and_the_catalog_say_who_manages_a_skill() -> None:
    ann, boss, _ = _acme()
    told = {"ann-notes": "no key", "house-style": _BY}
    listed = _ask(_Managing(), ann, path="skills/editor/?include=readonly")["skills"]
    assert _told(listed) == told
    assert _told(_ask(_Managing(), ann, path="skills/")) == told
    (theirs,) = _ask(_Managing(), boss)["skills"]
    assert (theirs["managed"], "editable" in theirs) == (_BY, False), "a label locks nothing"


def test_every_answer_to_a_write_says_who_manages_the_skill() -> None:
    _, boss, company = _acme()
    item = f"skills/editor/{company.pk}/"
    answers = [
        _ask(_Managing(), boss, "post", _DRAFT | {"scope": "shared"}),
        _ask(_Managing(), boss, "put", _DRAFT | {"name": "sorting"}, path=item),
        _ask(_Managing(), boss, "patch", {"enabled": False}, path=item),
        _ask(_Managing(), boss, "patch", {"scope": "shared"}, path=item),
    ]
    assert [answer.get("managed") for answer in answers] == [_BY] * 4


def test_a_skill_that_left_the_callers_reach_is_not_asked_about() -> None:
    ann, boss, company = _acme()
    TenantSkill.objects.update(created_by=ann)
    asked: list[Any] = []

    class Watching(SharingPolicy):
        def managed(self, request: Any, row: TenantSkill) -> Managed:
            asked.append(row.pk)
            return Managed(by="Northwind")

    item = f"skills/editor/{company.pk}/"
    answer = _ask(Watching(), boss, "patch", {"scope": "personal"}, path=item)

    assert (answer["scopes"], "managed" in answer, asked) == ([], False, [])


def test_a_write_cannot_say_who_manages_a_skill() -> None:
    ann, _, _ = _acme()
    sent = _DRAFT | {"managed": {"by": "Me"}, "editable": False, "copyable": False}
    answer = _ask(_Managing(), ann, "post", sent)
    assert not answer.keys() & {"managed", "editable", "copyable"}


@pytest.mark.parametrize("by", ["", "  "])
def test_a_label_with_no_text_is_no_label(by: str) -> None:
    ann, _, _ = _acme()

    class Blank(TenantSkillPolicy):
        def managed(self, request: Any, row: TenantSkill) -> Managed:
            return Managed(by=by)

    assert _told(_ask(Blank(), ann)["skills"]) == {"ann-notes": "no key"}


def test_a_lazily_translated_name_is_served_as_text() -> None:
    ann, _, _ = _acme()

    class Lazy(TenantSkillPolicy):
        def managed(self, request: Any, row: TenantSkill) -> Managed:
            return Managed(by=lazystr("Northwind"))

    assert _told(_ask(Lazy(), ann)["skills"]) == {"ann-notes": _BY}


def _saying(**told: Any) -> Any:
    """A policy whose every skill is managed by Northwind, with ``told`` besides."""

    class Saying(TenantSkillPolicy):
        def managed(self, request: Any, row: TenantSkill) -> Managed:
            return Managed(by="Northwind", **told)

    return Saying()


def test_a_reason_a_link_and_the_apps_own_keys_are_served_with_the_name() -> None:
    ann, _, _ = _acme()
    link = ManagedLink(url="https://help.example/templates", label="About templates")
    policy = _saying(reason=lazystr("Ask the desk."), link=link, custom={"templateId": 3})

    expected = _BY | {
        "reason": "Ask the desk.",
        "link": {"url": "https://help.example/templates", "label": "About templates"},
        "custom": {"templateId": 3},
    }
    assert _told(_ask(policy, ann)["skills"]) == {"ann-notes": expected}
    assert _told(_ask(policy, ann, path="skills/"))["ann-notes"] == expected


@pytest.mark.parametrize(
    "told",
    [
        pytest.param({"reason": " "}, id="blank-reason"),
        pytest.param({"reason": {"code": 7}}, id="reason-of-another-type"),
        pytest.param({"link": "https://help.example"}, id="link-of-another-type"),
        pytest.param({"link": ManagedLink(url="/help", label="Help")}, id="relative-link"),
        pytest.param({"link": ManagedLink(url="javascript:x()", label="Help")}, id="script-link"),
        pytest.param({"link": ManagedLink(url="https://a.example", label=" ")}, id="no-label"),
        pytest.param({"custom": {"row": object()}}, id="not-json"),
        pytest.param({"custom": {"share": float("nan")}}, id="not-a-number"),
        pytest.param({"custom": ["a", "list"]}, id="no-object"),
    ],
)
def test_a_part_that_cannot_be_served_costs_only_itself(told: dict[str, Any]) -> None:
    ann, _, _ = _acme()
    assert _told(_ask(_saying(**told), ann)["skills"]) == {"ann-notes": _BY}


def test_an_answer_of_the_apps_own_type_may_have_only_a_name(
    caplog: pytest.LogCaptureFixture,
) -> None:
    @dataclass(frozen=True)
    class Owner:
        by: str

    class Own(TenantSkillPolicy):
        def managed(self, request: Any, row: TenantSkill) -> Any:
            return Owner(by="Northwind")

    ann, _, _ = _acme()

    assert _told(_ask(Own(), ann)["skills"]) == {"ann-notes": _BY}
    assert caplog.records == []


def test_custom_keys_that_cannot_be_read_cost_only_themselves() -> None:
    @dataclass(frozen=True)
    class Owner:
        by: str

        @property
        def custom(self) -> Any:
            raise RuntimeError("no keys today")

    class Own(TenantSkillPolicy):
        def managed(self, request: Any, row: TenantSkill) -> Any:
            return Owner(by="Northwind")

    ann, _, _ = _acme()

    assert _told(_ask(Own(), ann)["skills"]) == {"ann-notes": _BY}


class _Broken(TenantSkillPolicy):
    def managed(self, request: Any, row: TenantSkill) -> Managed:
        raise LookupError("a reason nobody else may see")


class _Async(TenantSkillPolicy):
    async def managed(self, request: Any, row: TenantSkill) -> Managed:
        return Managed(by="Northwind")


class _Unset(TenantSkillPolicy):
    managed = None


@pytest.mark.parametrize(
    ("policy", "logged"),
    [
        (_Broken, "LookupError"),
        (_Async, None),
        (_Unset, None),
        (TenantSkillPolicy, None),
    ],
)
def test_a_hook_that_gives_no_label_costs_only_the_label(
    policy: Any,
    logged: str | None,
    caplog: pytest.LogCaptureFixture,
    recwarn: pytest.WarningsRecorder,
) -> None:
    ann, _, _ = _acme()

    assert _told(_ask(policy(), ann)["skills"]) == {"ann-notes": "no key"}

    lines = [r.getMessage() for r in caplog.records if r.name == managed_entry_module.__name__]
    assert [line.rsplit(": ", 1)[1] for line in lines] == ([] if logged is None else [f"{logged}."])
    assert "a reason" not in caplog.text
    gc.collect()
    assert not [w for w in recwarn if "never awaited" in str(w.message)]


@pytest.mark.parametrize("hook", ["managed", "scanner", "scope", "place", "name_taken", "later"])
def test_the_mounts_policy_has_an_optional_hook_only_where_the_hosts_has_it(hook: str) -> None:
    class Having(TenantSkillPolicy):
        pass

    answer = object()
    setattr(Having, hook, answer)

    assert getattr(ReservingPolicy(Having(), []), hook) is answer
    assert not hasattr(ReservingPolicy(TenantSkillPolicy(), []), hook)


def test_the_mounts_policy_can_be_copied() -> None:
    made = copy.copy(ReservingPolicy(_Managing(), ["summarize"]))
    assert (made.names, callable(made.managed)) == ({"summarize"}, True)


@pytest.mark.django_db(transaction=True)
async def test_a_run_gets_a_policy_that_says_who_manages_a_skill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ann, _, _ = await sync_to_async(_acme)()
    told: dict[str, Managed | None] = {}

    class Asking(StoredSkills):
        async def for_run(self, ctx: Any) -> Any:
            await sync_to_async(self._ask)()
            return await super().for_run(ctx)

        def _ask(self) -> None:
            for row in self.policy.visible(self.request):
                told[row.name] = who_manages(self.policy, self.request, row)

    monkeypatch.setattr(utils, "StoredSkills", Asking)

    events = await _events(_server(_Managing()), ann)

    assert events[-1]["type"] == "RUN_FINISHED"
    assert told == {"ann-notes": None, "house-style": Managed(by="Northwind")}
