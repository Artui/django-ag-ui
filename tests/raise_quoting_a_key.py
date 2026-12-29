from __future__ import annotations

from typing import Any, NoReturn

KEY = "s3cret"
_URL = f"https://linear.example/mcp?key={KEY}"


def raise_quoting_a_key(*args: Any, **kwargs: Any) -> NoReturn:
    """An error whose text, and whose cause's text, quote a URL that carries a key."""
    try:
        raise ValueError(f"bad URL {_URL}")
    except ValueError as cause:
        raise RuntimeError(f"cannot reach {_URL}") from cause


RAISED = f"(raised at {__file__}:{raise_quoting_a_key.__code__.co_firstlineno + 5})"
