from __future__ import annotations

from collections.abc import Callable

from django.core.checks import CheckMessage
from django.urls import URLPattern


class CheckedPattern(URLPattern):
    """A route whose urls check also runs its mount's own; Django checks every pattern."""

    def __init__(self, route: URLPattern, extra: Callable[[], list[CheckMessage]]) -> None:
        super().__init__(route.pattern, route.callback, route.default_args, route.name)
        self._extra = extra

    def check(self) -> list[CheckMessage]:
        return [*super().check(), *self._extra()]


__all__ = ["CheckedPattern"]
