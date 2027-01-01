from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import islice
from typing import Any

from asgiref.sync import iscoroutinefunction
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from django_spec_agents.utils import sync_answer

from django_ag_ui.constants import MAX_MENTION_MATCHES
from django_ag_ui.mentions.types.agent_mention_source import AgentMentionSource
from django_ag_ui.mentions.types.mention_match import MentionMatch
from django_ag_ui.mentions.types.mention_ref import MentionRef

_TOLD = "a named agent, which works on its own"


def agent_mention_source(
    model: Any,
    *,
    name: str = "agents",
    trigger: str = "@",
    label: str = "Agents",
    find: Callable[[HttpRequest, str, Sequence[Any]], Iterable[Any]] | None = None,
) -> AgentMentionSource:
    """The named agents of ``model`` a person may mention, by name or by handle.

    ``model`` is your django-spec-agents ``AbstractNamedAgent`` subclass, and its
    ``agent_policy()`` decides both halves: an agent is offered, and resolves, when it is
    ``visible(request)``, enabled, and ``can_mention(request, agent)`` allows it. Any other reads
    as not found. Raises ``ImproperlyConfigured`` for a model with no policy.

    A match shows the agent's ``shown_name()`` and its ``description``, and its id is the handle.
    Agents whose names read the same show their handles too.

    ``find(request, query, agents)`` replaces how the list is searched and ordered: it answers
    those of ``agents`` that match, best first. ``agents`` are the visible, enabled ones, already
    loaded, in the order of their names; any other it answers is left out. It is sync, and an
    ``async def`` raises ``ImproperlyConfigured``. See
    [Order and search](mentions.md#order-and-search).

    Two sources cannot share a trigger. To find people and agents under one ``@``, see
    [Agents under `@`](mentions.md#agents-under).
    """
    if model.agent_policy() is None:
        raise ImproperlyConfigured(f"{model.__name__}.agent_policy() must return its policy")
    if iscoroutinefunction(find):  # ty: ignore[deprecated]
        raise ImproperlyConfigured(
            "agent_mention_source(find=) is declared 'async def', but it is called "
            "synchronously, off the event loop, so it may use the ORM: declare it 'def'"
        )

    def search(request: HttpRequest, query: str) -> list[MentionMatch]:
        policy = model.agent_policy()
        names = {agent: _name(agent) for agent in policy.visible(request) if agent.enabled}
        agents = sorted(names, key=lambda agent: (names[agent].casefold(), agent.handle))
        alike = Counter(shown.casefold() for shown in names.values())
        offered = {agent.handle: agent for agent in agents}

        def matches() -> Iterator[MentionMatch]:
            found = (
                (agent for agent in agents if _matches(names[agent], agent.handle, query))
                if find is None
                else find(request, query, agents)
            )
            for handle in dict.fromkeys(agent.handle for agent in found):
                agent = offered.get(handle)
                if agent is None or not sync_answer(policy.can_mention(request, agent)):
                    continue
                shown = names[agent]
                is_shared = shown != handle and alike[shown.casefold()] > 1
                yield MentionMatch(
                    id=handle,
                    kind=AGENT_PRINCIPAL_KIND,
                    label=f"{shown} ({handle})" if is_shared else shown,
                    description=str(agent.description or "").strip() or None,
                )

        return list(islice(matches(), MAX_MENTION_MATCHES))

    def resolve(request: HttpRequest, refs: Sequence[MentionRef]) -> dict[tuple[str, str], str]:
        asked = {ref.id for ref in refs if ref.kind == AGENT_PRINCIPAL_KIND}
        policy = model.agent_policy()
        return {
            (AGENT_PRINCIPAL_KIND, agent.handle): _told(agent)
            for agent in policy.visible(request)
            if agent.handle in asked
            and agent.enabled
            and sync_answer(policy.can_mention(request, agent))
        }

    return AgentMentionSource(
        name=name,
        trigger=trigger,
        label=label,
        kinds=(AGENT_PRINCIPAL_KIND,),
        search=search,
        resolve=resolve,
    )


def _matches(name: str, handle: str, query: str) -> bool:
    """The handle holds ``query``, or the name its every word: a ``-`` stands for a space."""
    words = query.casefold().split("-")
    return query.lower() in handle or (
        name != handle and all(word in name.casefold() for word in words)
    )


def _name(agent: Any) -> str:
    """What a person reads for ``agent``, on one line; a host may word it blank or lazily."""
    return " ".join(str(agent.shown_name()).split()) or agent.handle


def _told(agent: Any) -> str:
    """What the model reads of ``agent``: a person wrote the name, so it stands quoted."""
    name = _name(agent)
    return _TOLD if name == agent.handle else f"{_TOLD}: {name!r} (handle {agent.handle!r})"


__all__ = ["agent_mention_source"]
