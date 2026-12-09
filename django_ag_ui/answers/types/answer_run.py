from __future__ import annotations

from dataclasses import dataclass, field

from django.http import HttpRequest

from django_ag_ui.answers.types.answer_skill import AnswerSkill
from django_ag_ui.answers.types.answer_subject import AnswerSubject

_ATTRIBUTE = "_ag_ui_answer_run"


@dataclass
class AnswerRun:
    """One answer run of either kind: its id, instructions, input, skill, subject, failed tools."""

    run_id: str
    failed: list[str] = field(default_factory=list)
    instructions: str = ""
    body: bytes = b""
    skill: AnswerSkill | None = None
    subject: AnswerSubject | None = None

    def attach(self, request: HttpRequest) -> None:
        setattr(request, _ATTRIBUTE, self)

    @staticmethod
    def of(request: HttpRequest) -> AnswerRun | None:
        return getattr(request, _ATTRIBUTE, None)


__all__ = ["AnswerRun"]
