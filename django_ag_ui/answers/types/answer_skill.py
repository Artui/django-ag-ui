from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest

from django_ag_ui.answers.types.answer_subject import AnswerSubject

LABEL_FIELD = "{label}"


@dataclass(frozen=True)
class AnswerSkill:
    """One answer an [`AnswersServer`][django_ag_ui.AnswersServer] serves at ``answers/<name>/``.

    ``prompt`` holds ``{label}``, replaced by the subject's canonical label. ``subject``
    is called as ``subject(request, subject_id)`` off the event loop and returns an
    [`AnswerSubject`][django_ag_ui.AnswerSubject], or ``None``, which answers 404: it is
    the consumer's permission check. A changed prompt changes ``revision``, so every
    stored answer of the skill goes stale.
    """

    name: str
    prompt: str
    subject: Callable[[HttpRequest, str], AnswerSubject | None]

    def __post_init__(self) -> None:
        if not self.name or "/" in self.name:
            raise ImproperlyConfigured(f"AnswerSkill name {self.name!r} must be one URL segment")
        if LABEL_FIELD not in self.prompt:
            raise ImproperlyConfigured(f"AnswerSkill {self.name!r} prompt has no {LABEL_FIELD}")

    @property
    def revision(self) -> str:
        """A hash of the server-side prompt, part of every answer key."""
        return hashlib.sha256(self.prompt.encode()).hexdigest()[:16]

    def prompt_for(self, label: str) -> str:
        """The prompt with ``{label}`` replaced by ``label``."""
        return self.prompt.replace(LABEL_FIELD, label)


__all__ = ["AnswerSkill"]
