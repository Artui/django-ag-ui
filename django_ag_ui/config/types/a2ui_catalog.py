from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeAlias

from django.http import HttpRequest

A2UICatalog: TypeAlias = dict[str, Any] | Callable[[HttpRequest], dict[str, Any] | None]

__all__ = ["A2UICatalog"]
