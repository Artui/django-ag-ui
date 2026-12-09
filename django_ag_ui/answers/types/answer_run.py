from __future__ import annotations

from dataclasses import dataclass, field

from django.http import HttpRequest

_ATTRIBUTE = "_ag_ui_answer_run"


@dataclass
class AnswerRun:
    """One answer run of either kind: its id, and the tools whose calls failed in it."""

    run_id: str
    failed: list[str] = field(default_factory=list)

    def attach(self, request: HttpRequest) -> None:
        setattr(request, _ATTRIBUTE, self)

    @staticmethod
    def of(request: HttpRequest) -> AnswerRun | None:
        return getattr(request, _ATTRIBUTE, None)


__all__ = ["AnswerRun"]
