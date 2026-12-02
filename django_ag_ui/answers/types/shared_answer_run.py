from __future__ import annotations

from dataclasses import dataclass, field

from django.http import HttpRequest

_ATTRIBUTE = "_ag_ui_shared_answer_run"


@dataclass
class SharedAnswerRun:
    """One shared run: what its audit entry names, and the tools whose calls failed.

    It rides the run request only, which no tool sees."""

    skill: str
    subject_id: str
    key: str
    reader: str | None
    failed: list[str] = field(default_factory=list)

    def attach(self, request: HttpRequest) -> None:
        setattr(request, _ATTRIBUTE, self)

    @staticmethod
    def of(request: HttpRequest) -> SharedAnswerRun | None:
        return getattr(request, _ATTRIBUTE, None)


__all__ = ["SharedAnswerRun"]
