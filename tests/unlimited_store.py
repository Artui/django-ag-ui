from __future__ import annotations

from typing import Any


class UnlimitedStore:
    """A step store as it is without ``list_newest_runs``, which harness's protocol leaves out."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        if name == "list_newest_runs":
            raise AttributeError(name)
        return getattr(self._inner, name)
