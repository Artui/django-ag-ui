from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from django.contrib.auth.models import User
from django.db import models
from django.http import HttpRequest
from django_spec_agents.named_agents import (
    AbstractNamedAgent,
    AgentIdentityResolver,
    NamedAgentPolicy,
)
from django_spec_agents.work_items import AbstractWorkItem, WorkQueue


class TeamAgent(AbstractNamedAgent):
    """A named agent of a team, its sponsor's ``last_name``; its identity is a user row."""

    sponsor = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")

    @classmethod
    def agent_policy(cls) -> TeamAgentPolicy:
        return TeamAgentPolicy()

    @classmethod
    def identity_resolver(cls) -> AgentIdentityResolver:
        return _Identities()


class TeamAgentPolicy(NamedAgentPolicy[TeamAgent]):
    def visible(self, request: HttpRequest) -> Iterable[TeamAgent]:
        return TeamAgent.objects.filter(sponsor__last_name=request.user.last_name)

    def can_mention(self, request: HttpRequest, agent: TeamAgent) -> bool:
        return not agent.handle.startswith("quiet")

    def can_delegate(self, chain: Sequence[Any], agent: TeamAgent) -> bool:
        return True

    def can_write(self, request: HttpRequest, agent: TeamAgent) -> bool:
        return False

    def sponsor_valid(self, agent: TeamAgent) -> bool:
        return agent.sponsor.last_name != "gone"


class _Identities:
    def principal_for(self, agent: Any) -> Any:
        return User.objects.get(username=agent.identity_key)


class TeamWork(AbstractWorkItem):
    """Work for a team agent; a test sets ``queue`` to the queue its items run on."""

    queue: WorkQueue | None = None

    @classmethod
    def named_agent_model(cls) -> type[TeamAgent]:
        return TeamAgent

    @classmethod
    def work_queue(cls) -> WorkQueue | None:
        return cls.queue


class UnruledAgent(AbstractNamedAgent):
    """A named agent model that returns no policy."""

    sponsor = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")


class DeskAgent(AbstractNamedAgent):
    """An agent people edit; a test sets ``policy``, and ``spending`` to have it counted."""

    policy: Any = None
    spending: Any = None
    sponsor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="+")
    name = models.CharField(max_length=200, blank=True, default="")
    description = models.CharField(max_length=50, null=True, blank=True)

    @classmethod
    def agent_policy(cls) -> Any:
        return cls.policy

    @classmethod
    def identity_resolver(cls) -> AgentIdentityResolver:
        return _Identities()

    @classmethod
    def spend_store(cls) -> Any:
        return cls.spending


class NamelessAgent(AbstractNamedAgent):
    """A named agent model that leaves out two of the texts."""

    name = None
    instructions = None
    sponsor = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")

    @classmethod
    def agent_policy(cls) -> TeamAgentPolicy:
        return TeamAgentPolicy()
