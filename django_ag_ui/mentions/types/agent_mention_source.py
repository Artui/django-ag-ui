from __future__ import annotations

from dataclasses import dataclass

from django_ag_ui.mentions.types.mention_source import MentionSource


@dataclass(frozen=True)
class AgentMentionSource(MentionSource):
    """A source that finds named agents, which a run may then hand work to.

    What it resolves under the kind ``agent`` becomes the run's ``deps.mentioned_agents``, with
    the reference's ``id`` as the handle, and that is what django-spec-agents'
    ``DelegationToolset`` offers ``delegate_to`` for. So ``resolve`` decides whom a run may hand
    work to: it answers only for agents this user may address. Any other
    [`MentionSource`][django_ag_ui.MentionSource] only tells the agent a text, whatever its
    kinds. [`agent_mention_source`][django_ag_ui.agent_mention_source] builds one from your
    named agent model.
    """


__all__ = ["AgentMentionSource"]
