from __future__ import annotations

from collections.abc import Callable

from django.http import HttpRequest
from django.http.response import HttpResponseBase

BeforeChatRun = Callable[[HttpRequest, str, str], HttpResponseBase | None]
"""``before_run(request, thread_id, run_id)``: a response refuses the run, ``None`` starts it."""

__all__ = ["BeforeChatRun"]
