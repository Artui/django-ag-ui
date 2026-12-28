from __future__ import annotations

from collections.abc import Mapping, Sequence


def cut_from(
    name: str, held: Mapping[str, str | None], listed: Sequence[str]
) -> tuple[list[str], set[str | None]]:
    """What a cut at ``name`` takes of ``held``, and the runs of those ``listed`` ahead of it."""
    if name not in held:
        return [], set()
    after = list(held)[list(held).index(name) :]
    ahead = listed[: listed.index(name)] if name in listed else ()
    taken = [later for later in after if later not in ahead]
    return taken, {held[later] for later in after if later in ahead}


__all__ = ["cut_from"]
