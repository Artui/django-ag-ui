from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from django.http import HttpRequest

from django_ag_ui.mentions.types.mention_match import MentionMatch
from django_ag_ui.mentions.types.mention_ref import MentionRef


@dataclass(frozen=True)
class MentionSource:
    """What one trigger character finds in the composer, and what the agent is told of it.

    Passed as ``AGUIServer(mentions=[MentionSource(...)])``. Both callables may be sync or
    async; a sync one runs off the event loop, so it may use the ORM. See
    [Mentions](mentions.md).
    """

    name: str
    """The word a search names this source by, unique in the list."""

    trigger: str
    """The one character that opens the menu: not a letter, digit, whitespace or ``/``."""

    label: str
    """What the menu calls it."""

    kinds: Collection[str]
    """The kinds ``search`` offers and ``resolve`` answers. No two sources share one."""

    search: Callable[[HttpRequest, str], Iterable[MentionMatch] | Awaitable[Iterable[MentionMatch]]]
    """``search(request, query)``: the matches this user may see, best first. An empty query
    asks for suggestions."""

    resolve: Callable[
        [HttpRequest, Sequence[MentionRef]],
        Mapping[tuple[str, str], str] | Awaitable[Mapping[tuple[str, str], str]],
    ]
    """``resolve(request, refs)``: a short text by ``(kind, id)``, asked once per run, and again
    for each reference alone if a call with several raises. A key left out did not resolve,
    whether it is missing or not permitted."""


__all__ = ["MentionSource"]
