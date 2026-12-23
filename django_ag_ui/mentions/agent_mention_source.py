from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND

from django_ag_ui.constants import MAX_MENTION_MATCHES
from django_ag_ui.mentions.types.agent_mention_source import AgentMentionSource
from django_ag_ui.mentions.types.mention_match import MentionMatch
from django_ag_ui.mentions.types.mention_ref import MentionRef

_TOLD = "a named agent, which works on its own"


def agent_mention_source(
    model: Any, *, name: str = "agents", trigger: str = "@", label: str = "Agents"
) -> AgentMentionSource:
    """The named agents of ``model`` a person may mention, by handle.

    ``model`` is your django-spec-agents ``AbstractNamedAgent`` subclass, and its
    ``agent_policy()`` decides both halves: an agent is offered, and resolves, when it is
    ``visible(request)``, enabled, and ``can_mention(request, agent)`` allows it. Any other reads
    as not found. Raises ``ImproperlyConfigured`` for a model with no policy.

    Two sources cannot share a trigger. To find people and agents under one ``@``, see
    [Agents under `@`](mentions.md#agents-under).
    """
    if model.agent_policy() is None:
        raise ImproperlyConfigured(f"{model.__name__}.agent_policy() must return its policy")

    def addressable(request: HttpRequest) -> list[str]:
        policy = model.agent_policy()
        agents = [agent for agent in policy.visible(request) if agent.enabled]
        return sorted(agent.handle for agent in agents if policy.can_mention(request, agent))

    def search(request: HttpRequest, query: str) -> list[MentionMatch]:
        found = [handle for handle in addressable(request) if query.lower() in handle]
        return [
            MentionMatch(id=handle, kind=AGENT_PRINCIPAL_KIND, label=handle)
            for handle in found[:MAX_MENTION_MATCHES]
        ]

    def resolve(request: HttpRequest, refs: Sequence[MentionRef]) -> dict[tuple[str, str], str]:
        return {(AGENT_PRINCIPAL_KIND, handle): _TOLD for handle in addressable(request)}

    return AgentMentionSource(
        name=name,
        trigger=trigger,
        label=label,
        kinds=(AGENT_PRINCIPAL_KIND,),
        search=search,
        resolve=resolve,
    )


__all__ = ["agent_mention_source"]
