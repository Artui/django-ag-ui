from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest
from django.http.response import HttpResponseBase

from django_ag_ui.answers.types.answer_skill import AnswerSkill

BeforeRun = Callable[[HttpRequest, AnswerSkill, str, str], HttpResponseBase | None]
"""``before_run(request, skill, key, run_id)``: a response refuses the run, ``None`` starts it."""

__all__ = ["BeforeRun"]
