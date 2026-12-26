from __future__ import annotations

import pytest

from django_ag_ui.agent import agui_headless_runner


class JobClock:
    """The clock a worker's job measures its ``timeout=`` by, which a test moves on.
    The runs keep real time, so a turn can spend the job's limit and still finish."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.skipped = 0.0
        clock = self

        class _Job(agui_headless_runner._Job):
            @property
            def deadline(self) -> float:
                return self._deadline - clock.skipped

            @deadline.setter
            def deadline(self, value: float) -> None:
                self._deadline = value

        monkeypatch.setattr(agui_headless_runner, "_Job", _Job)

    def skip(self, seconds: float) -> None:
        self.skipped += seconds


__all__ = ["JobClock"]
