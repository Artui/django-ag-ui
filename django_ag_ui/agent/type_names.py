from __future__ import annotations


def type_names(error: BaseException) -> str:
    """Class names only, of `error` and all behind it: a message or traceback can quote a key."""
    names: dict[str, None] = {}
    seen: set[int] = set()
    waiting: list[BaseException | None] = [error]
    while waiting:
        current = waiting.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        names[type(current).__name__] = None
        if isinstance(current, BaseExceptionGroup):
            waiting += current.exceptions
        waiting += [current.__cause__, current.__context__]
    return ", ".join(names)


__all__ = ["type_names"]
