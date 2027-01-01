from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from django.contrib.auth.models import User
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.http import Http404, HttpRequest
from django_service_specs import NotPermitted

from tests.agentapp.desk import DRAFT, BareDeskPolicy, DeskPolicy, answered, desk_agent, send
from tests.agentapp.models import DeskAgent

pytestmark = pytest.mark.django_db

_TOO_LONG = [
    ("name", 120),
    ("description", 50),
    ("instructions", 20_000),
]


def _stored() -> list[dict[str, Any]]:
    return list(DeskAgent.objects.order_by("pk").values())


def test_a_create_answers_the_whole_row(editor: Any) -> None:
    extra = {"handle": "ceo", "limits": {"runUsd": "9"}, "ownTools": ["send_reminder"]}

    row = answered(send(editor, "post", DRAFT | extra), 201)

    agent = DeskAgent.objects.get()
    assert {key: row[key] for key in DRAFT} == DRAFT
    assert (row["id"], row["handle"]) == (str(agent.pk), agent.handle)
    assert agent.handle.startswith("weekly-report-")
    assert agent.agent_id == "helper"
    assert (row["state"], row["sponsor"], row["ownTools"]) == ("on", "Eve Ray", [])
    assert row["canWrite"] is True
    assert row["limits"] == {"runUsd": None, "dayUsd": None}


@pytest.mark.parametrize("amount", [0.1, "0.1", Decimal("0.1")])
def test_an_amount_a_new_agent_starts_with_is_sent_as_the_row_holds_it(
    editor: Any, monkeypatch: pytest.MonkeyPatch, amount: Any
) -> None:
    monkeypatch.setattr(
        DeskPolicy,
        "new_agent",
        lambda self, request: DeskAgent(sponsor=request.user, charter_run_usd=amount),
    )

    assert answered(send(editor, "post", DRAFT), 201)["limits"]["runUsd"] == "0.1000"


def _raises(error: Exception) -> Any:
    def new_agent(self: Any, request: Any) -> Any:
        raise error

    return new_agent


def test_a_policy_that_says_why_no_more_are_made_is_quoted_and_the_list_still_read(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(DeskPolicy, "new_agent", _raises(ValidationError("Five at most.")))

    assert answered(send(editor))["canCreate"] is False
    assert answered(send(editor, "post", DRAFT), 400) == {"error": "Five at most."}


def test_who_may_not_create_is_told_so_and_refused(
    member: Any, editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def waits(self: Any, request: HttpRequest) -> DeskAgent:
        return DeskAgent(sponsor=request.user)

    def refused(user: Any) -> None:
        assert answered(send(user))["canCreate"] is False
        answered(send(user, "post", DRAFT), 403)
        answered(send(user, "post", {"name": 1}), 403)
        assert _stored() == []

    refused(member)
    for hook in (_raises(PermissionDenied()), _raises(NotPermitted("no")), waits):
        monkeypatch.setattr(DeskPolicy, "new_agent", hook)
        refused(editor)
    monkeypatch.setattr(DeskPolicy, "new_agent", lambda self, request: DeskAgent())
    refused(member)
    monkeypatch.setattr(DeskAgent, "policy", BareDeskPolicy())
    refused(editor)


def test_an_async_new_agent_is_named_in_the_log(
    editor: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def waits(self: Any, request: HttpRequest) -> DeskAgent:
        return DeskAgent(sponsor=request.user)

    monkeypatch.setattr(DeskPolicy, "new_agent", waits)
    answered(send(editor))

    assert "DeskPolicy.new_agent is async" in caplog.text


def test_whether_one_may_create_is_judged_by_the_agent_it_would_make(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        DeskPolicy, "can_write", lambda self, request, agent: agent.agent_id == "helper"
    )

    assert answered(send(editor))["canCreate"] is True
    assert answered(send(editor, id="other"))["canCreate"] is False


def test_a_new_agent_of_the_wrong_model_is_the_developers_fault(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(DeskPolicy, "new_agent", lambda self, request: User())

    with pytest.raises(ImproperlyConfigured, match="unsaved"):
        send(editor, "post", DRAFT)


def test_a_create_nobody_answers_for_is_a_conflict(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(DeskPolicy, "new_agent", lambda self, request: DeskAgent())

    assert answered(send(editor, "post", DRAFT), 409)["code"] == "needs_sponsor"
    assert _stored() == []


def test_a_replace_changes_the_texts_and_nothing_else(editor: Any) -> None:
    agent = desk_agent(
        "weekly", editor, charter_tools=["list_invoices"], charter_run_usd=Decimal("2")
    )
    DeskAgent.objects.update(enabled=False, paused_reason="It failed.")
    before = _stored()[0]
    sent = {"name": "  Weekly   report ", "description": "", "instructions": " Be brief.\n"}

    row = answered(send(editor, "put", sent | {"enabled": True, "handle": "x"}, to=agent))

    assert (row["name"], row["instructions"]) == ("Weekly report", "Be brief.")
    assert (row["state"], row["pausedReason"]) == ("paused", "It failed.")
    after = _stored()[0]
    changed = {key for key in after if after[key] != before[key]}
    assert changed == {"name", "description", "instructions", "updated_at"}


@pytest.mark.parametrize(("field", "limit"), _TOO_LONG)
def test_a_text_that_is_too_long_names_its_field_and_the_limit(
    editor: Any, field: str, limit: int
) -> None:
    agent = desk_agent("weekly", editor)
    before = _stored()
    longest = DRAFT | {field: "\N{GRINNING FACE}" * limit}

    for method, to in (("post", None), ("put", agent)):
        body = answered(send(editor, method, DRAFT | {field: "a" * (limit + 1)}, to=to), 400)
        assert body["field"] == field
        assert body["code"] == f"{field}_too_long"
        assert body["params"] == {"limit": limit}
    assert _stored() == before
    assert answered(send(editor, "put", longest, to=agent))[field] == longest[field]


@pytest.mark.parametrize("field", list(DRAFT))
@pytest.mark.parametrize("value", [None, 7, "a\x00b", "a\ud800b", ...])
def test_a_text_that_is_no_text_names_its_field(editor: Any, field: str, value: Any) -> None:
    body = DRAFT | {field: value}
    if value is ...:
        del body[field]

    assert answered(send(editor, "post", body), 400)["field"] == field
    assert _stored() == []


def test_instructions_the_scanner_flags_are_refused(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Flagged:
        flagged = True

        def summary(self) -> str:
            return "an override"

    class Scanner:
        def scan(self, text: str, *, source: str) -> Flagged:
            return Flagged()

    monkeypatch.setattr(DeskPolicy, "scanner", Scanner(), raising=False)

    body = answered(send(editor, "post", DRAFT), 400)

    assert body["field"] == "instructions"
    assert "code" not in body


def test_what_the_hosts_own_rule_refuses_is_a_400(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(error: ValidationError) -> dict[str, Any]:
        def provision(self: Any, request: Any, agent: Any) -> None:
            raise error

        monkeypatch.setattr(DeskPolicy, "provision", provision)
        return answered(send(editor, "post", DRAFT), 400)

    short = ValidationError("Too long.", code="max_length", params={"limit_value": 5})
    assert refuse(ValidationError("Not today.")) == {"error": "Not today."}
    assert refuse(ValidationError({"handle": "Taken."})) == {"error": "Taken."}
    taken = ValidationError({"name": ValidationError("Taken.", code="name_taken")})
    assert refuse(taken) == {"error": "Taken.", "field": "name", "code": "name_taken"}
    assert refuse(ValidationError({"name": short})) == {
        "error": "Too long.",
        "field": "name",
        "code": "name_too_long",
        "params": {"limit": 5},
    }
    long_handle = ValidationError("Long.", code="max_length", params={"limit_value": 5})
    assert refuse(ValidationError({"handle": long_handle})) == {
        "error": "Long.",
        "code": "max_length",
    }
    brief = ValidationError("Too short.", code="min_length", params={"limit_value": 5})
    assert refuse(ValidationError({"name": brief}))["code"] == "min_length"
    bare = ValidationError({"name": ValidationError("Too long.", code="max_length")})
    assert refuse(bare) == {"error": "Too long.", "field": "name", "code": "max_length"}


def test_a_member_who_may_not_write_is_refused_every_write(member: Any, editor: Any) -> None:
    agent = desk_agent("weekly", editor)
    before = _stored()
    limits = {"runUsd": None, "dayUsd": None, "ownTools": []}

    for method, body in (
        ("put", DRAFT),
        ("patch", {"enabled": False}),
        ("patch", {"enabled": True, "answerForIt": True}),
        ("patch", {"limits": limits}),
        ("patch", {}),
    ):
        assert answered(send(member, method, body, to=agent), 403)["error"]
    assert _stored() == before


def test_an_agent_the_mount_does_not_show_the_caller_is_not_found(admin: Any) -> None:
    hidden, elsewhere = desk_agent("hidden", admin), desk_agent("there", admin, agent_id="other")
    before = _stored()

    for to in (hidden, elsewhere, "999", "nonsense"):
        answered(send(admin, "put", DRAFT, to=to), 404)
        answered(send(admin, "patch", {"enabled": False}, to=to), 404)
    assert _stored() == before


def test_an_agent_deleted_meanwhile_is_not_found(
    editor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = desk_agent("weekly", editor)

    def deletes(self: Any, request: Any, each: Any) -> bool:
        DeskAgent.objects.filter(pk=agent.pk).delete()
        return True

    monkeypatch.setattr(DeskPolicy, "can_write", deletes)

    answered(send(editor, "put", DRAFT, to=agent), 404)


@pytest.mark.parametrize("refusal", [PermissionDenied, NotPermitted])
def test_a_refusal_without_words_still_says_something(
    editor: Any, monkeypatch: pytest.MonkeyPatch, refusal: type[Exception]
) -> None:
    def provision(self: Any, request: Any, agent: Any) -> None:
        raise refusal

    monkeypatch.setattr(DeskPolicy, "provision", provision)

    assert answered(send(editor, "post", DRAFT), 403)["error"]


@pytest.mark.parametrize(
    ("error", "raised"),
    [
        (PermissionDenied("no"), RuntimeError),
        (Http404("no"), RuntimeError),
        (NotPermitted("no"), NotPermitted),
        (ValidationError("no"), ValidationError),
    ],
)
@pytest.mark.parametrize("hook", ["sponsor_name", "row_extras"])
def test_a_write_that_was_saved_is_never_answered_as_refused(
    editor: Any, monkeypatch: pytest.MonkeyPatch, hook: str, error: Any, raised: Any
) -> None:
    def refuses(self: Any, request: Any, agent: Any) -> Any:
        raise error

    agent = desk_agent("weekly", editor)
    monkeypatch.setattr(DeskPolicy, hook, refuses, raising=False)

    with pytest.raises(raised):
        send(editor, "put", DRAFT, to=agent)
    assert DeskAgent.objects.get().name == DRAFT["name"]
