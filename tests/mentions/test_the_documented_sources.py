from __future__ import annotations

import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import Group, User
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.types.conversation import Conversation

from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.mentions import AgentMentionSource, MentionRef, MentionSource
from django_ag_ui.mentions.checked_mentions import checked_mentions
from tests.agentapp import models
from tests.agentapp.team import named_agent, person
from tests.authed_request_factory import AuthedAsyncRequestFactory

pytestmark = pytest.mark.django_db(transaction=True)

_PAGE = (Path(__file__).parents[2] / "docs/mentions.md").read_text()


def _documented(module: str = "mentions") -> dict[str, Any]:
    """What the page's ``myproject/<module>.py`` blocks define."""
    defined: dict[str, Any] = {}
    title = f'```python title="myproject/{module}.py"\n'
    for block in re.findall(rf"{title}(.*?)```", _PAGE, re.S):
        exec(block, defined)
    return defined


def _request(user: Any, **search: str) -> Any:
    request = AuthedAsyncRequestFactory().get("/", search)
    request.user = user
    return request


def _ref(kind: str, id: str) -> MentionRef:
    return MentionRef(id=id, kind=kind, label="x", text="@x")


def test_the_people_source_offers_and_resolves_only_who_the_caller_may_see() -> None:
    people: MentionSource = _documented()["people"]
    team = Group.objects.create(name="sales")
    ana, bob, eve = (User.objects.create_user(n, f"{n}@example.com") for n in ("ana", "bob", "eve"))
    for member in (ana, bob):
        member.groups.add(team)
    refs = [_ref("person", id) for id in (str(bob.pk), str(eve.pk), "not-a-number", "9" * 30)]

    assert [m.label for m in people.search(_request(ana), "")] == ["ana", "bob"]
    assert people.resolve(_request(ana), refs) == {("person", str(bob.pk)): "bob, bob@example.com"}


async def test_the_conversations_source_resolves_to_the_title_of_the_callers_own() -> None:
    conversations: MentionSource = _documented()["conversations"]
    ana, bob = [await sync_to_async(User.objects.create_user)(name) for name in ("ana", "bob")]
    asked = [{"id": "m1", "role": "user", "content": "Quarterly numbers"}]
    for owner in (ana, bob):
        await DefaultConversationStore().save(
            Conversation(thread_id=f"t-{owner.username}", messages=asked), request=_request(owner)
        )

    (match,) = await conversations.search(_request(ana), "QUARTER")
    resolved = await conversations.resolve(_request(ana), [_ref("conversation", "t-bob")])
    inside = await conversations.search(_request(ana, thread="t-ana"), "quarter")
    unknown = await conversations.search(_request(ana, thread="t-new"), "quarter")

    assert (match.id, match.label) == ("t-ana", "Quarterly numbers")
    assert resolved == {("conversation", "t-ana"): "Quarterly numbers"}
    assert (inside, [m.id for m in unknown]) == ([], ["t-ana"])


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("plan-q3", {"Q3 budget plan"}),
        ("budget-plan", {"Q3 budget plan"}),
        ("BUDGET-", {"Q3 budget plan", "Q3-budget"}),
        ("q3-budget", {"Q3 budget plan", "Q3-budget"}),
        ("plan-payroll", set()),
        ("plan", {"Q3 budget plan", "Holiday plan"}),
        ("", {"Q3 budget plan", "Q3-budget", "Holiday plan"}),
    ],
)
async def test_the_conversations_source_finds_the_titles_holding_every_word(
    query: str, found: set[str]
) -> None:
    conversations: MentionSource = _documented()["conversations"]
    ana = await sync_to_async(User.objects.create_user)("ana")
    for number, title in enumerate(("Q3 budget plan", "Q3-budget", "Holiday plan")):
        asked = [{"id": "m1", "role": "user", "content": title}]
        await DefaultConversationStore().save(
            Conversation(thread_id=f"t-{number}", messages=asked), request=_request(ana)
        )

    matches = await conversations.search(_request(ana), query)

    assert {match.label for match in matches} == found


def test_the_agents_source_and_people_and_agents_under_one_trigger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, contents in (("models", vars(models)), ("mentions", _documented())):
        module = ModuleType(f"myproject.{name}")
        vars(module).update({k: v for k, v in contents.items() if not k.startswith("__")})
        monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setitem(sys.modules, "myproject", ModuleType("myproject"))
    ana, team = person("ana"), Group.objects.create(name="sales")
    ana.groups.add(team)
    named_agent("triage", ana)
    defined = _documented("agent_mentions")
    refs = [_ref("person", str(ana.pk)), _ref("agent", "triage"), _ref("agent", "nobody")]

    assert [m.id for m in defined["agents"].search(_request(ana), "")] == ["triage"]
    everyone = defined["everyone"]
    assert isinstance(everyone, AgentMentionSource)
    assert [(m.kind, m.label) for m in everyone.search(_request(ana), "a")] == [
        ("agent", "triage"),
        ("person", "ana"),
    ]
    assert set(everyone.resolve(_request(ana), refs)) == {
        ("person", str(ana.pk)),
        ("agent", "triage"),
    }


def test_the_documented_find_reads_the_description_and_lists_the_callers_own_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = ModuleType("myproject.models")
    vars(module)["TeamAgent"] = models.TeamAgent
    monkeypatch.setitem(sys.modules, "myproject", ModuleType("myproject"))
    monkeypatch.setitem(sys.modules, module.__name__, module)
    ana, bob = person("ana"), person("bob")
    named_agent("a-1", bob, name="Accounts", description="Sums up sales.")
    named_agent("z-1", ana, name="Weekly sales")
    named_agent("triage", ana)
    source = _documented("own_agents_first")["agents"]

    assert [m.id for m in source.search(_request(ana), "")] == ["triage", "z-1", "a-1"]
    assert [m.id for m in source.search(_request(ana), "SALES")] == ["z-1", "a-1"]
    assert [m.id for m in source.search(_request(ana), "sums-sales")] == ["a-1"]


def test_the_documented_sources_may_be_mounted_together() -> None:
    defined = _documented()
    sources = [defined["people"], defined["conversations"]]

    assert checked_mentions(sources, run_context=build_ag_ui_config().run_context) == tuple(sources)
