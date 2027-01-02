from __future__ import annotations

from typing import Any

import pytest

from django_ag_ui import AgentMentionSource, MentionSource, agent_mention_source
from tests.agentapp.desk import desk_agent, rows
from tests.agentapp.models import DeskAgent, TeamAgent

pytestmark = pytest.mark.django_db


def _resolving(answer: Any, *, kind: str = "agent", of: Any = AgentMentionSource) -> MentionSource:
    return of(
        name="agents",
        trigger="@",
        label="Agents",
        kinds=(kind,),
        search=lambda request, query: [],
        resolve=answer,
    )


def _all(request: Any, refs: Any) -> dict[Any, str]:
    return {(ref.kind, ref.id): "an agent" for ref in refs}


def test_the_policy_says_whom_the_caller_may_mention(member: Any) -> None:
    desk_agent("weekly", member)
    desk_agent("quiet", member)
    desk_agent("sleeping", member, enabled=False)
    desk_agent("quiet-too", member, enabled=False)

    listed = rows(member, mentions=[agent_mention_source(DeskAgent)])

    assert {handle: row["canMention"] for handle, row in listed.items()} == {
        "weekly": True,
        "quiet": False,
        "sleeping": True,
        "quiet-too": False,
    }


def test_no_agent_is_mentioned_where_the_mount_has_no_source(member: Any) -> None:
    desk_agent("weekly", member)

    assert rows(member)["weekly"]["canMention"] is False


@pytest.mark.parametrize(
    ("source", "reached"),
    [
        (_resolving(_all), True),
        (_resolving(_all, kind="person"), False),
        (_resolving(_all, of=MentionSource), False),
        (_resolving(lambda request, refs: {}), False),
    ],
    ids=["agents", "another kind", "only tells a text", "finds nobody"],
)
def test_a_source_of_the_hosts_own_has_to_reach_the_agent(
    member: Any, source: MentionSource, reached: bool
) -> None:
    desk_agent("weekly", member)

    assert rows(member, mentions=[source])["weekly"]["canMention"] is reached


def test_an_agent_that_is_off_needs_a_source_of_agents_too(member: Any) -> None:
    desk_agent("sleeping", member, enabled=False)

    for kind, reached in (("agent", True), ("person", False)):
        source = _resolving(_all, kind=kind)
        assert rows(member, mentions=[source])["sleeping"]["canMention"] is reached


def test_a_source_over_another_model_reaches_nobody(member: Any) -> None:
    desk_agent("weekly", member)

    assert rows(member, mentions=[agent_mention_source(TeamAgent)])["weekly"]["canMention"] is False


def test_an_async_source_is_asked_as_a_run_asks_it(member: Any) -> None:
    async def resolve(request: Any, refs: Any) -> dict[Any, str]:
        return _all(request, refs)

    desk_agent("weekly", member)

    assert rows(member, mentions=[_resolving(resolve)])["weekly"]["canMention"] is True


def test_a_source_that_fails_costs_only_the_mention(
    member: Any, caplog: pytest.LogCaptureFixture
) -> None:
    def resolve(request: Any, refs: Any) -> Any:
        raise RuntimeError("the directory is down")

    desk_agent("weekly", member)

    assert rows(member, mentions=[_resolving(resolve)])["weekly"]["canMention"] is False
    assert "failed to resolve" in caplog.text
