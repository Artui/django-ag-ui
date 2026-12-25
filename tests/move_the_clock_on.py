from __future__ import annotations

import asyncio

import pytest


def move_the_clock_on(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """Move the running event loop's clock on, so what is due within ``seconds`` is due now."""
    loop = asyncio.get_running_loop()
    now = loop.time
    monkeypatch.setattr(loop, "time", lambda: now() + seconds)
