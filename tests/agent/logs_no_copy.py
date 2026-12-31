from __future__ import annotations

from typing import Any

import pytest

import django_ag_ui.agent.run_owner as run_owner_module
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun


class _LogsNoCopy(ThreadBeforeRun):
    @staticmethod
    def entry(messages: Any) -> dict[str, Any]:
        raise RuntimeError("the copy is not written")


def logs_no_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runs from here log no copy of their thread, as where that write failed."""
    monkeypatch.setattr(run_owner_module, "ThreadBeforeRun", _LogsNoCopy)


__all__ = ["logs_no_copy"]
