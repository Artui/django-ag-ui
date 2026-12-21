from __future__ import annotations

from collections.abc import Callable
from inspect import isawaitable
from typing import Any, TypeVar

from asgiref.sync import sync_to_async

T = TypeVar("T")


async def ask_source(call: Callable[..., Any], *args: Any, read: Callable[[Any], T]) -> T:
    """``read`` of what a sync or async ``call`` answers; a sync one's is read off the loop too."""

    def asked() -> Any:
        answer = call(*args)
        return answer if isawaitable(answer) else read(answer)

    answer = await sync_to_async(asked, thread_sensitive=True)()
    return read(await answer) if isawaitable(answer) else answer


__all__ = ["ask_source"]
