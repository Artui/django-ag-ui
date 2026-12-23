from __future__ import annotations

from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory

from django_ag_ui import AgentMentionSource, MentionMatch, MentionRef, agent_mention_source
from django_ag_ui.constants import MAX_MENTION_MATCHES
from tests.agentapp.models import TeamAgent, UnruledAgent
from tests.agentapp.team import named_agent, person

pytestmark = pytest.mark.django_db


@pytest.fixture
def request_of_ana() -> Any:
    ana = person("ana")
    for handle in ("triage", "billing"):
        named_agent(handle, ana)
    named_agent("off", ana, enabled=False)
    named_agent("quiet-one", ana)
    named_agent("theirs", person("bo", team="other"))
    request = RequestFactory().get("/")
    request.user = ana
    return request


def _ref(handle: str) -> MentionRef:
    return MentionRef(id=handle, kind="agent", label=handle, text=f"@{handle}")


def test_search_offers_only_the_enabled_agents_the_caller_may_address(request_of_ana: Any) -> None:
    source = agent_mention_source(TeamAgent)

    assert list(source.search(request_of_ana, "")) == [
        MentionMatch(id="billing", kind="agent", label="billing"),
        MentionMatch(id="triage", kind="agent", label="triage"),
    ]
    assert [match.id for match in source.search(request_of_ana, "TRI")] == ["triage"]


@pytest.mark.parametrize("handle", ["off", "quiet-one", "theirs", "nobody"])
def test_an_agent_the_caller_may_not_address_does_not_resolve(
    handle: str, request_of_ana: Any
) -> None:
    source = agent_mention_source(TeamAgent)

    found = source.resolve(request_of_ana, [_ref("triage"), _ref(handle)])

    assert ("agent", "triage") in found
    assert ("agent", handle) not in found


def test_a_search_answers_no_more_than_the_menu_shows(request_of_ana: Any) -> None:
    for number in range(MAX_MENTION_MATCHES):
        named_agent(f"many-{number:02}", request_of_ana.user)

    found = list(agent_mention_source(TeamAgent).search(request_of_ana, ""))

    assert len(found) == MAX_MENTION_MATCHES


def test_the_source_says_what_it_is_told() -> None:
    source = agent_mention_source(TeamAgent, name="bots", trigger="!", label="Bots")

    assert isinstance(source, AgentMentionSource)
    assert (source.name, source.trigger, source.label) == ("bots", "!", "Bots")
    assert source.kinds == ("agent",)


def test_a_model_with_no_policy_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="UnruledAgent"):
        agent_mention_source(UnruledAgent)
