from __future__ import annotations


class ThreadStoredError(RuntimeError):
    """A fork's claim was won on a thread that was stored since the fork first looked."""


__all__ = ["ThreadStoredError"]
