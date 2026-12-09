from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest
from django.http.response import HttpResponseBase

from django_ag_ui.answers.types.answer_skill import AnswerSkill

BeforeRun = Callable[[HttpRequest, AnswerSkill, str, str], HttpResponseBase | None]

__all__ = ["BeforeRun"]
