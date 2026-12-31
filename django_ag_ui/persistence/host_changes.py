from __future__ import annotations

from collections.abc import Sequence

from ag_ui.core import Message

from django_ag_ui.persistence.message_digest import message_digest
from django_ag_ui.persistence.types.host_change import HostChange


def host_changes(
    said: Sequence[tuple[str, str]], before: Sequence[HostChange], row: Sequence[Message]
) -> list[HostChange]:
    """What a host changed in ``row`` since a run stored it as ``said``, and ``before`` that."""
    if not said:
        return []
    now = {m.id: digest for m in row if (digest := message_digest(m)) is not None}
    known = {change.id: change for change in before}
    stored = dict(said)
    found: list[HostChange] = []
    turn = None
    for name, was in stored.items():
        prior = known.pop(name, None)
        held = now.get(name)
        if prior is not None and not prior.was:
            found += [HostChange(name, (), held, prior.after)] if held else []
            continue
        if prior is not None or held != was:
            texts = [*(prior.was if prior else ()), *([was] if held != was else [])]
            after = prior.after if prior else turn
            found.append(HostChange(name, tuple(dict.fromkeys(texts)), held, after))
        turn = name if was.startswith("p") else turn
    gone = [HostChange(one.id, one.was, now.get(one.id), one.after) for one in known.values()]
    new = [name for name in now if name not in stored and name not in known]
    return [*found, *gone, *(HostChange(name, (), now[name]) for name in new)]


__all__ = ["host_changes"]
